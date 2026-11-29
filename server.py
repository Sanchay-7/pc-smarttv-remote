"""SmartTV - turn a Windows PC into a smart TV that you control from your phone.

Run with SmartTV.exe (built via build_exe.bat), start.bat (visible console), or start_silent.vbs (hidden).
Everything the server does is written to server.log, so problems are never invisible.
"""
import base64, ctypes, hashlib, hmac, ipaddress, json, os, re, secrets, socket, subprocess
import sys, threading, time, traceback, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import quote_plus, urlsplit
from urllib.request import urlopen

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    HAS_AES = True
except ImportError:
    HAS_AES = False

FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", HERE) if FROZEN else HERE
WIN = os.name == "nt"
TV_TITLE = "SmartTV Home"  # must match <title> in tv.html

# ----------------------------------------------------------------------------
# Logging (works with a console, hidden, pythonw, or frozen .exe; never raises)
# ----------------------------------------------------------------------------
LOG_PATH = os.path.join(HERE, "server.log")
try:
    if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 400_000:
        os.replace(LOG_PATH, LOG_PATH + ".old")
    _LOG = open(LOG_PATH, "a", encoding="utf-8", errors="replace", buffering=1)
except OSError:
    _LOG = None


def log(msg="", to_file=True):
    text = str(msg)
    if to_file and _LOG:
        try:
            _LOG.write(text + "\n")
        except Exception:
            pass
    try:
        if sys.stdout is not None:
            sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")
            sys.stdout.flush()
    except Exception:
        pass


def _excepthook(etype, value, tb):
    log("".join(traceback.format_exception(etype, value, tb)))


sys.excepthook = _excepthook
threading.excepthook = lambda a: _excepthook(a.exc_type, a.exc_value, a.exc_traceback)


def asset_path(filename):
    """Prefer editable files sitting next to SmartTV.exe; fall back to bundled copy."""
    local = os.path.join(HERE, filename)
    if os.path.isfile(local):
        return local
    bundled = os.path.join(BUNDLE_DIR, filename)
    if os.path.isfile(bundled):
        return bundled
    return local


# ----------------------------------------------------------------------------
# Config (apps.json) and private state (state.json: PIN + signing secret)
# ----------------------------------------------------------------------------
CONFIG_ERROR = ""


def read_json(path, default):
    global CONFIG_ERROR
    try:
        with open(path, encoding="utf-8-sig") as f:  # utf-8-sig: tolerate Notepad's BOM
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        CONFIG_ERROR = f"{os.path.basename(path)} is not valid JSON: {e}"
        log("[!] " + CONFIG_ERROR)
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as e:
        log(f"[!] Could not save {os.path.basename(path)}: {e}")


CFG = read_json(asset_path("apps.json"), {})
if not isinstance(CFG, dict):
    CFG = {}
try:
    PORT = int(CFG.get("port", 5050))
    if not 1024 <= PORT <= 65535:
        raise ValueError
except (TypeError, ValueError):
    PORT = 5050


def clean_apps(raw):
    apps, seen = [], set()
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        aid, url = str(a.get("id") or "").strip(), str(a.get("url") or "").strip()
        scheme = urlsplit(url).scheme.lower()
        if not aid or not url or aid in seen or scheme not in ("http", "https") or url.startswith("-"):
            log(f"[!] Skipping invalid or duplicate app entry: {a!r}")
            continue
        seen.add(aid)
        name = str(a.get("name") or aid).strip()
        color = str(a.get("color") or "")
        apps.append({
            "id": aid, "name": name, "url": url,
            "icon": str(a.get("icon") or name[:1] or "*"),
            "color": color if re.fullmatch(r"#[0-9a-fA-F]{3,8}", color) else "#4a4678",
            "browser": str(a.get("browser") or "").lower(),  # optional: brave | edge | chrome
        })
    return apps


APP_LIST = clean_apps(CFG.get("apps"))
APPS = {a["id"]: a for a in APP_LIST}
PUBLIC_APPS = [{k: a[k] for k in ("id", "name", "icon", "color")} for a in APP_LIST]

STATE_PATH = os.path.join(HERE, "state.json")
STATE_LOCK = threading.Lock()
_state = read_json(STATE_PATH, {})
if not isinstance(_state, dict):
    _state = {}


def gen_pin():
    return f"{secrets.randbelow(1_000_000):06d}"


def valid_pin(p):
    return isinstance(p, str) and len(p) == 6 and p.isdigit()


def _clean_sessions(raw):
    now = time.time()
    if not isinstance(raw, dict):
        return {}
    items = [(str(k), int(v)) for k, v in raw.items() if isinstance(v, (int, float)) and v > now]
    items.sort(key=lambda kv: kv[1], reverse=True)
    return dict(items[:50])


def save_state():
    write_json(STATE_PATH, {"pin": PIN, "secret": SECRET.hex(), "sessions": _clean_sessions(SESSIONS)})


_seed = str(CFG.get("pin", "")).strip()  # an old 6-digit pin in apps.json is used once as the seed
PIN = _state.get("pin") if valid_pin(_state.get("pin")) else (_seed if valid_pin(_seed) else gen_pin())
try:
    SECRET = bytes.fromhex(_state.get("secret", ""))
    if len(SECRET) != 32:
        raise ValueError
except ValueError:
    SECRET = secrets.token_bytes(32)
SESSIONS = _clean_sessions(_state.get("sessions"))
save_state()


def rotate():
    """New PIN, new signing secret, and clear active sessions: every paired phone must pair again."""
    global PIN, SECRET, _qr_cache
    with STATE_LOCK:
        PIN, SECRET = gen_pin(), secrets.token_bytes(32)
        SESSIONS.clear()
        _qr_cache = (0.0, "", b"", "")
        save_state()
        SEEN.clear()


# ----------------------------------------------------------------------------
# Pairing, sessions, rate limiting
# ----------------------------------------------------------------------------
SEEN = {}  # phone ip -> last time it talked to us
FAILS = {}  # ip -> {"n": int, "until": float, "strikes": int, "ts": float}
GLOBAL_FAILS = []  # timestamps of recent failed pairings from anyone
_qr_cache = (0.0, "", b"", "")  # (refresh_at, pin_snap, secret_snap, token)
QR_TTL = 1800  # QR links expire after 30 minutes
QR_CACHE_TTL = 1200  # Keep displayed QR steady for 20 minutes to avoid camera flicker


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hmac(msg):
    return hmac.new(SECRET, msg, hashlib.sha256).digest()


def same(a, b):
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def pair_token():
    """Encrypted, expiring token for the QR code (cached for steady display; rotates on refresh/TTL)."""
    global _qr_cache
    with STATE_LOCK:
        now = time.time()
        refresh_at, pin_snap, sec_snap, cached_tok = _qr_cache
        if cached_tok and now < refresh_at and pin_snap == PIN and sec_snap == SECRET:
            return cached_tok
        exp = int(now) + QR_TTL
        if HAS_AES:
            key = hashlib.sha256(b"qr-aes:" + SECRET).digest()
            nonce = os.urandom(12)
            ct = AESGCM(key).encrypt(nonce, json.dumps({"p": PIN, "exp": exp}).encode(), None)
            tok = "a." + _b64(nonce + ct)
        else:
            body = _b64(json.dumps({"exp": exp, "n": secrets.token_hex(6)}).encode())
            sig = _b64(_hmac(b"qr:" + PIN.encode() + b":" + body.encode()))
            tok = f"h.{body}.{sig}"
        _qr_cache = (now + QR_CACHE_TTL, PIN, SECRET, tok)
        return tok


def verify_pair_token(tok):
    try:
        if not tok or "." not in tok:
            return False
        kind, rest = tok.split(".", 1)
        if kind == "a" and HAS_AES:
            raw = _unb64(rest)
            nonce, ct = raw[:12], raw[12:]
            key = hashlib.sha256(b"qr-aes:" + SECRET).digest()
            data = json.loads(AESGCM(key).decrypt(nonce, ct, None).decode("utf-8"))
            return data.get("exp", 0) > time.time() and same(data.get("p", ""), PIN)
        if kind == "h":
            body, sig = rest.split(".", 1)
            expected = _b64(_hmac(b"qr:" + PIN.encode() + b":" + body.encode()))
            if not same(sig, expected):
                return False
            return json.loads(_unb64(body)).get("exp", 0) > time.time()
        return False
    except Exception:
        return False


def make_session():
    now = int(time.time())
    exp = now + 30 * 86400
    jti = secrets.token_hex(8)
    body = _b64(json.dumps({"jti": jti, "exp": exp}).encode())
    tok = body + "." + _b64(_hmac(b"sess:" + body.encode()))
    with STATE_LOCK:
        SESSIONS[jti] = exp
        save_state()
    return tok


def _parse_session(tok):
    try:
        body, sig = tok.split(".", 1)
        if not same(sig, _b64(_hmac(b"sess:" + body.encode()))):
            return None
        data = json.loads(_unb64(body))
        if data.get("exp", 0) <= time.time():
            return None
        return data.get("jti")
    except Exception:
        return None


def verify_session(tok):
    jti = _parse_session(tok)
    if not jti:
        return False
    with STATE_LOCK:
        exp = SESSIONS.get(jti, 0)
        if exp > time.time():
            return True
        if jti in SESSIONS:
            SESSIONS.pop(jti, None)
            save_state()
        return False


def revoke_session(tok):
    jti = _parse_session(tok)
    if not jti:
        return False
    with STATE_LOCK:
        if jti in SESSIONS:
            SESSIONS.pop(jti, None)
            save_state()
            return True
    return False


def pair_allowed(ip):
    now = time.time()
    GLOBAL_FAILS[:] = [t for t in GLOBAL_FAILS if now - t < 60]
    for k in [k for k, v in FAILS.items() if now - v.get("ts", 0) > 3600 and v.get("until", 0) < now]:
        FAILS.pop(k, None)
    if len(GLOBAL_FAILS) >= 30:
        return False, 30
    info = FAILS.get(ip)
    if info and info["until"] > now:
        return False, int(info["until"] - now) + 1
    return True, 0


def pair_result(ip, ok):
    if ok:
        FAILS.pop(ip, None)
        return
    now = time.time()
    GLOBAL_FAILS.append(now)
    e = FAILS.setdefault(ip, {"n": 0, "until": 0, "strikes": 0, "ts": now})
    e["ts"] = now
    e["n"] += 1
    if e["n"] >= 5:  # 5 wrong tries -> 30s, then 60s, 120s ... up to 15 min
        e["until"] = now + min(30 * 2 ** e["strikes"], 900)
        e["strikes"] += 1
        e["n"] = 0


def connected_count():
    now = time.time()
    for k in [k for k, t in SEEN.items() if now - t >= 300]:
        SEEN.pop(k, None)
    return sum(1 for t in SEEN.values() if now - t < 30)


# ----------------------------------------------------------------------------
# Networking helpers
# ----------------------------------------------------------------------------
_ip_cache = (0.0, "")


def _usable(ip):
    return bool(ip) and not ip.startswith(("127.", "169.254.", "192.168.56.", "0."))


def lan_ip():
    """The PC's address on the Wi-Fi/Ethernet network the phone is on (cached for 5 s)."""
    global _ip_cache
    if time.time() - _ip_cache[0] < 5 and _ip_cache[1]:
        return _ip_cache[1]
    ip = ""
    for target in ("8.8.8.8", "1.1.1.1", "192.168.1.1", "10.255.255.255"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect((target, 80))
            cand = s.getsockname()[0]
            s.close()
            if _usable(cand):
                ip = cand
                break
        except OSError:
            pass
    if not ip:
        try:
            ip = next((c for c in socket.gethostbyname_ex(socket.gethostname())[2] if _usable(c)), "")
        except OSError:
            pass
    ip = ip or "127.0.0.1"
    _ip_cache = (time.time(), ip)
    return ip


def host_ok(header):
    """Only answer requests addressed to an IP, localhost or this PC's name.
    This blocks DNS-rebinding attacks from web pages on other domains."""
    if not header:
        return False
    h = header.strip().lower()
    if h.startswith("["):
        h = h[1:h.find("]")] if "]" in h else h
    elif h.count(":") == 1:
        h = h.rsplit(":", 1)[0]
    if h == "localhost":
        return True
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    me = socket.gethostname().lower()
    return h in (me, me + ".local", me + ".lan")


def normalize_url(text):
    """Accepts 'hotstar.com', 'https://x.y', or search words. Rejects non-web schemes."""
    t = str(text or "").strip()
    if not t or len(t) > 2000:
        raise ValueError("empty or too long")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", t):
        if urlsplit(t).scheme not in ("http", "https"):
            raise ValueError("only http/https links are allowed")
        return t
    if " " in t or ("." not in t and not t.lower().startswith("localhost")):
        return "https://search.brave.com/search?q=" + quote_plus(t)
    return "https://" + t


# ----------------------------------------------------------------------------
# Windows input / window control
# ----------------------------------------------------------------------------
KEYS = {"up": [0x26], "down": [0x28], "left": [0x25], "right": [0x27], "ok": [0x0D],
        "back": [0x12, 0x25], "esc": [0x1B], "space": [0x20], "bksp": [0x08], "fs": [0x7A],
        "mute": [0xAD], "vdown": [0xAE], "vup": [0xAF], "next": [0xB0], "prev": [0xB1], "play": [0xB3]}
EXT = {0x25, 0x26, 0x27, 0x28}
INPUT_LOCK = threading.Lock()
LAUNCHED = set()  # window handles of apps we opened (closed again by Home)

if WIN:
    from ctypes import wintypes as W
    U = ctypes.windll.user32
    K32 = ctypes.windll.kernel32

    class MI(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_ulong),
                    ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.POINTER(ctypes.c_ulong))]

    class KI(ctypes.Structure):
        _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("extra", ctypes.POINTER(ctypes.c_ulong))]

    class HI(ctypes.Structure):
        _fields_ = [("msg", ctypes.c_ulong), ("l", ctypes.c_ushort), ("h", ctypes.c_ushort)]

    class IU(ctypes.Union):
        _fields_ = [("mi", MI), ("ki", KI), ("hi", HI)]

    class INP(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("u", IU)]

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, W.HWND, W.LPARAM)

    def _sig(fn, res, *args):  # declare signatures so 64-bit window handles are never truncated
        fn.restype, fn.argtypes = res, list(args)

    _sig(U.SendInput, W.UINT, W.UINT, ctypes.POINTER(INP), ctypes.c_int)
    _sig(U.EnumWindows, W.BOOL, WNDENUMPROC, W.LPARAM)
    _sig(U.IsWindowVisible, W.BOOL, W.HWND)
    _sig(U.IsWindow, W.BOOL, W.HWND)
    _sig(U.IsIconic, W.BOOL, W.HWND)
    _sig(U.GetWindow, W.HWND, W.HWND, W.UINT)
    _sig(U.GetWindowLongW, ctypes.c_long, W.HWND, ctypes.c_int)
    _sig(U.GetWindowTextW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
    _sig(U.GetClassNameW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
    _sig(U.GetForegroundWindow, W.HWND)
    _sig(U.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
    _sig(U.PostMessageW, W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    _sig(U.ShowWindow, W.BOOL, W.HWND, ctypes.c_int)
    _sig(U.BringWindowToTop, W.BOOL, W.HWND)
    _sig(U.SetForegroundWindow, W.BOOL, W.HWND)
    _sig(U.SwitchToThisWindow, None, W.HWND, W.BOOL)
    _sig(U.AttachThreadInput, W.BOOL, W.DWORD, W.DWORD, W.BOOL)
    _sig(K32.GetCurrentThreadId, W.DWORD)
    _sig(K32.GetConsoleWindow, W.HWND)
    _sig(K32.GetStdHandle, W.HANDLE, W.DWORD)
    _sig(K32.GetConsoleMode, W.BOOL, W.HANDLE, ctypes.POINTER(W.DWORD))
    _sig(K32.SetConsoleMode, W.BOOL, W.HANDLE, W.DWORD)

    def sendinput(i):
        U.SendInput(1, ctypes.byref(i), ctypes.sizeof(INP))

    def key(vk, up=False, scan=0, uni=False):
        f = (2 if up else 0) | (4 if uni else 0) | (1 if vk in EXT else 0)
        sendinput(INP(1, IU(ki=KI(vk, scan, f, 0, None))))

    def mouse(flags, dx=0, dy=0, data=0):
        sendinput(INP(0, IU(mi=MI(dx, dy, data & 0xFFFFFFFF, flags, 0, None))))

    def tap(vks):
        for v in vks:
            key(v)
        for v in reversed(vks):
            key(v, True)

    def typ(s):
        for ch in s:
            if ch == "\n":
                tap([0x0D])
                continue
            b = ch.encode("utf-16-le")
            for n in range(0, len(b), 2):
                c = int.from_bytes(b[n:n + 2], "little")
                key(0, False, c, True)
                key(0, True, c, True)

    def _txt(h, fn, n=256):
        b = ctypes.create_unicode_buffer(n)
        fn(h, b, n)
        return b.value

    def windows():
        out = []
        cb = WNDENUMPROC(lambda h, l: (out.append(h) if U.IsWindowVisible(h) else None) or True)
        U.EnumWindows(cb, 0)
        return out

    def is_main_window(h):
        """A real top-level window with a title (not a tooltip, tray icon or helper)."""
        if not U.IsWindowVisible(h) or U.GetWindow(h, 4):  # 4 = GW_OWNER
            return False
        if U.GetWindowLongW(h, -20) & 0x80:  # WS_EX_TOOLWINDOW
            return False
        return bool(_txt(h, U.GetWindowTextW))

    def find_tv():
        return next((h for h in windows() if TV_TITLE in _txt(h, U.GetWindowTextW)), None)

    def force_front(h):
        """Bring a window to the front even though we are a background process."""
        try:
            if U.IsIconic(h):
                U.ShowWindow(h, 9)  # SW_RESTORE
            key(0x12)
            key(0x12, True)  # an Alt tap makes Windows allow the focus change
            cur = K32.GetCurrentThreadId()
            fg = U.GetForegroundWindow()
            fg_tid = U.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = bool(fg_tid and fg_tid != cur and U.AttachThreadInput(cur, fg_tid, True))
            try:
                U.BringWindowToTop(h)
                U.SetForegroundWindow(h)
            finally:
                if attached:
                    U.AttachThreadInput(cur, fg_tid, False)
            U.SwitchToThisWindow(h, True)
        except Exception as e:
            log(f"[!] force_front failed: {e}")

    def wait_for_window(match, timeout):
        end = time.time() + timeout
        while time.time() < end:
            for h in windows():
                if match(h):
                    return h
            time.sleep(0.2)
        return None

    SAFE_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                    "ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")

    def home():
        """Close the SmartTV-launched app(s) and bring the TV home screen forward."""
        tv = find_tv()
        targets = {h for h in LAUNCHED if U.IsWindow(h) and h != tv}
        for h in targets:
            U.PostMessageW(h, 0x10, 0, 0)  # WM_CLOSE
        LAUNCHED.clear()
        if targets:
            time.sleep(0.4)
        if tv:
            force_front(tv)

    def disable_quickedit():
        """Clicking inside a console window freezes the program until Enter is pressed. Turn that off."""
        if not K32.GetConsoleWindow():
            return
        try:
            h = K32.GetStdHandle(-10)
            mode = W.DWORD()
            if K32.GetConsoleMode(h, ctypes.byref(mode)):
                K32.SetConsoleMode(h, (mode.value | 0x0080) & ~0x0040)
        except Exception:
            pass

# ----------------------------------------------------------------------------
# Launching the browser / apps
# ----------------------------------------------------------------------------
BROWSERS = {
    "brave": ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
    "edge": ("Microsoft", "Edge", "Application", "msedge.exe"),
    "chrome": ("Google", "Chrome", "Application", "chrome.exe"),
}

# Flags for Microsoft Edge streaming apps: prevents EcoQoS/Efficiency Mode throttling,
# keeps GPU rasterization active for PlayReady 1080p/4K playback, and allows TV autoplay.
EDGE_STREAM_FLAGS = [
    "--autoplay-policy=no-user-gesture-required",
    "--disable-features=UseEcoQoSForBackgroundProcess",
    "--disable-background-timer-throttling",
    "--enable-gpu-rasterization",
]


def _registered_path(exe):
    """Where Windows says an app is installed (covers custom install folders)."""
    if not WIN:
        return None
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe) as k:
                    p = winreg.QueryValue(k, None)
                    if p and os.path.isfile(p):
                        return p
            except OSError:
                pass
    except ImportError:
        pass
    return None


def find_browser(pref="brave"):
    order = [pref] if pref in BROWSERS else []
    order += [n for n in ("brave", "edge", "chrome") if n not in order]
    for name in order:
        for env in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            base = os.environ.get(env)
            if base:
                p = os.path.join(base, *BROWSERS[name])
                if os.path.isfile(p):
                    return name, p
        p = _registered_path(BROWSERS[name][-1])
        if p:
            return name, p
    return None, None


def spawn_browser(url, kiosk=False, pref=None):
    default_browser = str(CFG.get("browser", "brave")).lower()
    name, exe = find_browser(pref or default_browser)
    if not exe:
        log("[!] Brave/Edge/Chrome not found - using the default browser.")
        webbrowser.open(url)
        return False
    if kiosk:
        args = [exe, "--kiosk", "--no-first-run",
                "--user-data-dir=" + os.path.join(HERE, "launcher-profile")]
        if name == "edge":
            args.append("--edge-kiosk-type=fullscreen")
    else:
        args = [exe, "--new-window", "--start-fullscreen"]
        if name == "edge":
            args.extend(EDGE_STREAM_FLAGS)
    try:
        subprocess.Popen(args + [url])
        log(f"Started {name}: {url}")
        return True
    except OSError as e:
        log(f"[!] Could not start {name}: {e} - using the default browser.")
        webbrowser.open(url)
        return False


def _focus_new_app(before):
    end = time.time() + 12
    while time.time() < end:
        time.sleep(0.15)
        for h in windows():
            if h not in before and is_main_window(h) and _txt(h, U.GetClassNameW, 64).startswith("Chrome_WidgetWin_"):
                LAUNCHED.add(h)
                force_front(h)
                return


def launch_app(url, pref=None):
    before = set(windows()) if WIN else None
    spawn_browser(url, False, pref)
    if before is not None:  # without this the new window opens BEHIND the TV home screen
        threading.Thread(target=_focus_new_app, args=(before,), daemon=True).start()


def kill_stale_tv_browser():
    """Close leftover browser processes that still hold our private launcher profile.
    Such a process swallows the new launch and never shows a window. Your normal Brave is not touched."""
    if not WIN:
        return
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*launcher-profile*' "
          "-and $_.Name -match '^(brave|msedge|chrome)\\.exe$' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000, timeout=20)
        time.sleep(0.7)
    except Exception as e:
        log(f"[!] Could not clean up old TV browser processes: {e}")


def launch_tv():
    if "--startup" in sys.argv:
        # Give Windows desktop shell & Wi-Fi a moment to settle on login
        time.sleep(4)
    url = f"http://localhost:{PORT}/"
    kill_stale_tv_browser()
    if not spawn_browser(url, True) or not WIN:
        return
    match = lambda w: TV_TITLE in _txt(w, U.GetWindowTextW)
    h = wait_for_window(match, 15)
    if not h:
        log("[!] No TV window after 15 s. Closing leftover browser processes and trying once more ...")
        kill_stale_tv_browser()
        spawn_browser(url, True)
        h = wait_for_window(match, 25)
    if h:
        force_front(h)
        log("TV home screen is open.")
        return
    log("[!] The TV window still has not appeared. Visible windows right now:")
    for w in windows()[:40]:
        t = _txt(w, U.GetWindowTextW)
        if t:
            log("      " + t)
    log("    Open http://localhost:%d/ in Brave by hand, and send me this log." % PORT)


# ----------------------------------------------------------------------------
# Commands from the phone / TV page
# ----------------------------------------------------------------------------
def _spawn_quiet(cmd):
    subprocess.Popen(cmd, creationflags=0x08000000 if WIN else 0)  # CREATE_NO_WINDOW


POWER = {"sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
         "restart": ["shutdown", "/r", "/t", "0"],
         "shutdown": ["shutdown", "/s", "/t", "0"]}


def run(d):
    t = d.get("t")
    if t == "launch":
        if d.get("id"):
            app = APPS.get(str(d["id"]))
            if not app:
                raise ValueError("unknown app")
            return launch_app(app["url"], app["browser"] or None)
        # Arbitrary website / search from phone remote opens in default browser (Brave)
        return launch_app(normalize_url(d.get("url")), "brave")
    # validate everything first, so bad requests are rejected the same way on every OS
    if t not in ("key", "text", "move", "scroll", "click", "power"):
        raise ValueError("unknown command")
    if t == "key" and d.get("k") != "home" and d.get("k") not in KEYS:
        raise ValueError("unknown key")
    if t == "power" and d.get("a") not in POWER:
        raise ValueError("unknown power action")
    if not WIN:
        return
    with INPUT_LOCK:
        if t == "key":
            if d["k"] == "home":
                home()
            else:
                tap(KEYS[d["k"]])
        elif t == "text":
            typ(str(d.get("s", ""))[:2000])
        elif t == "move":
            mouse(1, max(-2000, min(2000, int(d.get("dx", 0)))), max(-2000, min(2000, int(d.get("dy", 0)))))
        elif t == "scroll":
            mouse(0x800, 0, 0, max(-3000, min(3000, int(d.get("dy", 0)))))
        elif t == "click":
            b = d.get("b")
            dn, up = (8, 16) if b == "right" else (2, 4)
            for _ in range(2 if b == "double" else 1):
                mouse(dn)
                mouse(up)
        elif t == "power":
            _spawn_quiet(POWER[d["a"]])


# ----------------------------------------------------------------------------
# HTTP server
# ----------------------------------------------------------------------------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15

    def address_string(self):  # avoid slow reverse-DNS lookups
        return self.client_address[0]

    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200, headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode("utf-8")
        text = ctype.startswith("text/") or ctype == "application/json"
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if text else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    # -- who is asking -------------------------------------------------------
    def is_local(self):
        ip = self.client_address[0]
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1") or ip == self.connection.getsockname()[0]

    def _bearer_token(self):
        a = self.headers.get("Authorization", "")
        return a[7:].strip() if a.startswith("Bearer ") else self.headers.get("X-Auth-Token", "")

    def authed(self):
        if self.is_local():
            return True
        tok = self._bearer_token()
        if tok and verify_session(tok):
            SEEN[self.client_address[0]] = time.time()
            return True
        return False

    def guard(self, post=False):
        """Reject requests aimed at us by web pages from other sites."""
        host = self.headers.get("Host", "")
        if not host_ok(host):
            self.reply({"error": "bad host"}, code=400)
            return False
        if post:
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != host.lower():
                self.reply({"error": "cross-site request blocked"}, code=403)
                return False
        return True

    # -- GET -----------------------------------------------------------------
    def do_GET(self):
        if not self.guard():
            return
        p = self.path.split("?")[0]
        if p in ("/", "/remote"):
            if p == "/" and not self.is_local():
                return self.reply(b"", code=302, headers={"Location": "/remote"})
            f = asset_path("tv.html" if p == "/" else "remote.html")
            try:
                with open(f, encoding="utf-8") as fh:
                    return self.reply(fh.read(), "text/html")
            except OSError:
                return self.reply({"error": os.path.basename(f) + " is missing"}, code=404)
        if p == "/favicon.ico":
            return self.reply(b"", "image/x-icon", code=204)
        if p == "/api/ping":
            return self.reply({"app": "smarttv", "v": 2})
        if p == "/api/info":
            base = f"http://{lan_ip()}:{PORT}"
            if self.is_local():  # the TV screen: full details
                return self.reply({"ok": True, "url": base + "/remote",
                                   "pairUrl": f"{base}/remote?pair={pair_token()}",
                                   "code": PIN, "apps": PUBLIC_APPS, "port": PORT,
                                   "connectedDevices": connected_count(), "configError": CONFIG_ERROR})
            ok = self.authed()  # a phone: never reveals the PIN or QR token
            return self.reply({"ok": ok, "url": base + "/remote", "apps": PUBLIC_APPS if ok else []})
        self.reply({"error": "not found"}, code=404)

    # -- POST ----------------------------------------------------------------
    def do_POST(self):
        # Always read the body first; leaving it unread corrupts the next request on a keep-alive connection.
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > 65536:
            self.close_connection = True
            return self.reply({"error": "bad request"}, code=400)
        raw = self.rfile.read(n) if n else b""
        if not self.guard(post=True):
            return
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            return self.reply({"error": "content-type must be application/json"}, code=415)
        try:
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.reply({"error": "invalid JSON"}, code=400)

        ip, p = self.client_address[0], self.path.split("?")[0]

        if p == "/api/pair":
            allowed, wait = pair_allowed(ip)
            if not allowed:
                return self.reply({"error": f"Too many wrong codes. Try again in {wait}s."}, code=429)
            token, code = str(data.get("pair") or "").strip(), str(data.get("code") or "").strip()
            ok = verify_pair_token(token) if token else (bool(code) and same(code, PIN))
            pair_result(ip, ok)
            if not ok:
                return self.reply({"error": "Wrong code, or the QR code is out of date."}, code=401)
            SEEN[ip] = time.time()
            return self.reply({"ok": True, "token": make_session()})

        if p == "/api/pair/refresh":
            if not self.authed():
                return self.reply({"error": "unauthorized"}, code=401)
            rotate()
            return self.reply({"ok": True, "code": PIN if self.is_local() else None})

        if p == "/api/pair/disconnect":
            if not self.authed():
                return self.reply({"error": "unauthorized"}, code=401)
            tok = self._bearer_token()
            if tok:
                revoke_session(tok)
            SEEN.pop(ip, None)
            return self.reply({"ok": True})

        if p in ("/api/cmd", "/api/command"):
            if not self.authed():
                return self.reply({"error": "unauthorized"}, code=401)
            try:
                run(data)
            except (ValueError, TypeError, KeyError) as e:
                return self.reply({"error": f"bad command: {e}"}, code=400)
            except Exception as e:
                log(f"[!] Command {data.get('t')!r} failed: {e}")
                return self.reply({"error": str(e)}, code=500)
            return self.reply({"ok": 1})

        self.reply({"error": "not found"}, code=404)


class FastHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WIN  # on Windows SO_REUSEADDR would let a second copy steal the port

    def get_request(self):
        sock, addr = super().get_request()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # no Nagle delay: snappier remote
        except OSError:
            pass
        return sock, addr


def smarttv_running():
    try:
        with urlopen(f"http://127.0.0.1:{PORT}/api/ping", timeout=1.5) as r:
            return json.load(r).get("app") == "smarttv"
    except Exception:
        return False


def main():
    log("-" * 60)
    log("Starting SmartTV ...")
    if WIN:
        disable_quickedit()
    try:
        srv = FastHTTPServer(("0.0.0.0", PORT), H)
    except OSError as e:
        if smarttv_running():
            log("SmartTV is already running - just opening the TV screen.")
            if "--no-browser" not in sys.argv:
                launch_tv()
            return
        log(f"[!] Cannot use port {PORT}: {e}")
        if getattr(e, "winerror", None) == 10013:
            log("    Windows has reserved this port. Change \"port\" in apps.json (try 5051 or 8123).")
        else:
            log("    Another program is using it. Run stop.bat, or change \"port\" in apps.json.")
        sys.exit(1)

    log("=" * 60, to_file=False)
    log("  SmartTV is running", to_file=False)
    log(f"  TV screen   : http://localhost:{PORT}/", to_file=False)
    log(f"  Phone remote: http://{lan_ip()}:{PORT}/remote", to_file=False)
    log(f"  Pairing code: {PIN}", to_file=False)
    log("=" * 60, to_file=False)
    log(f"SmartTV is running on port {PORT} (PIN and LAN URL hidden from log; check TV screen).")
    if CONFIG_ERROR:
        log("[!] " + CONFIG_ERROR)
    if not APP_LIST:
        log("[!] No apps loaded from apps.json - the TV will only show Pair and Power tiles.")

    if "--no-browser" not in sys.argv:
        threading.Thread(target=launch_tv, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("SmartTV stopped.")


if __name__ == "__main__":
    main()
