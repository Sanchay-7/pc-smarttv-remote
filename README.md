# SmartTV Console & Phone Remote

Turn a Windows PC into a fullscreen Smart TV dashboard that you can control from your smartphone over local Wi-Fi — with instant **QR code** and **6-digit PIN** pairing.

---

## Features

* **TV Home Screen (`tv.html`)**: Fullscreen app launcher grid with live clock/date, keyboard/remote navigation, auto-hiding cursor, power menu, and a pairing dialog.
* **Phone Remote (`remote.html`)**: Mobile web app with:
  * **Remote**: Home, Back, D-Pad + OK (hold-to-repeat), Volume/Mute, Media controls, Play/Pause, Fullscreen.
  * **Touchpad**: Smooth cursor movement, tap-to-click, scroll strip, and Left / Double / Right click buttons.
  * **Keyboard**: Send typed text directly to the TV, Backspace/Enter, and open websites or Brave search queries.
  * **Apps**: One-tap launcher for streaming apps configured in `apps.json`.
  * **Power**: Sleep, Restart, or Shut down the PC (with confirmation).
* **Pairing & Security**:
  * **Encrypted QR Token**: Uses AES-256-GCM (via `cryptography`, with HMAC-SHA256 fallback) and expires after 30 minutes.
  * **6-Digit Pairing Code**: Validated in constant time with exponential per-IP and global brute-force rate limiting.
  * **Session Management**: Issues 30-day signed session tokens with per-device revocation (**Unpair**) and global code rotation (**Refresh Code**).

---

## Requirements

* **OS**: Windows 10 or Windows 11
* **Python**: Python 3.8+ installed with **"Add python.exe to PATH"** checked (download from [python.org](https://www.python.org/downloads/))
* **Browser**: Brave, Microsoft Edge, or Google Chrome (falls back to default browser if none are found)
* **Optional Python package** (for AES-256-GCM encrypted QR tokens; otherwise HMAC-SHA256 fallback is used automatically):
  ```powershell
  pip install cryptography
  ```

---

## How to Run

### 1. Allow Port Through Windows Firewall (First-Time Setup)
Double-click **`fix_firewall.bat`** and click **Yes** when Windows asks for administrator permission.
* This opens TCP port `5050` (or the port in `apps.json`) for devices on your **local subnet only**.
* **Tip:** For best security and reliability, set your home Wi-Fi network profile to **Private** in Windows (**Settings → Network & internet → Wi-Fi → your network → Private network**).

### 2. Start the SmartTV Console
Double-click **`start.bat`**.
* A console window will open showing the local TV URL, your phone remote URL, and your 6-digit pairing code.
* Your browser will open `http://localhost:5050/` in fullscreen kiosk mode.
* Keep the console window open (or minimized) while using SmartTV.

### 3. Connect Your Phone
Make sure your phone and PC are on the **same Wi-Fi network**, then:
1. On the TV screen, click the **📱 Remote** pill in the top-right header, select the **📱 Pair Phone** tile, or press **`P`**.
2. Choose either pairing method:
   * **Scan QR Code (Instant)**: Point your phone camera at the QR code on the TV screen and open the link — your phone pairs automatically.
   * **Enter 6-Digit Code**: Open `http://<your-pc-lan-ip>:5050/remote` (shown on the TV pairing screen) in your phone browser and enter the 6-digit code.

### 4. Stop the Server
* Press **`Ctrl+C`** in the `start.bat` console window, **or**
* Double-click **`stop.bat`**.
* Press **`Alt+F4`** to close the fullscreen TV browser window.

---

## TV Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| **Arrow Keys** | Navigate app tiles / menus |
| **Enter** | Open selected app / activate focused button |
| **`P`** or **`Q`** | Open the Phone Pairing (QR & 6-digit code) dialog |
| **`R`** | Generate a new 6-digit pairing code (while pairing dialog is open) |
| **`Esc`** or **`Backspace`** | Close the pairing dialog or power menu |

---

## Optional: Run Hidden, Build `.exe`, or Auto-Start with Windows

* **Run without a visible console window**: Double-click **`start_silent.vbs`**.
* **Build standalone `SmartTV.exe` + enable Windows login auto-start**:
  1. Double-click **`build_exe.bat`** (automatically installs PyInstaller if needed, builds `SmartTV.exe`, and registers Windows Startup).
  2. To disable auto-start later, run **`uninstall_startup.bat`**.

---

## Customizing Apps & Port (`apps.json`)

Edit `apps.json` to change the port, default browser (`brave`, `edge`, or `chrome`), or app tiles:

```json
{
  "port": 5050,
  "pin": "",
  "browser": "brave",
  "apps": [
    {
      "id": "youtube",
      "name": "YouTube",
      "icon": "▶",
      "color": "#c4122f",
      "url": "https://www.youtube.com/tv",
      "browser": "edge"
    }
  ]
}
```

> **Note:** Leave `"pin": ""` in `apps.json`. Active pairing codes and signing secrets are managed automatically in `state.json`. Only `http://` and `https://` app URLs are permitted.

---

## Troubleshooting

* **Phone cannot connect / times out**:
  * Confirm your PC and phone are connected to the same Wi-Fi network (and not a guest Wi-Fi with client isolation).
  * Run **`fix_firewall.bat`** as administrator, or switch your home Wi-Fi to **Private** in Windows Settings.
  * Check that no VPN on your PC or phone is intercepting local LAN traffic.
* **Port already in use**:
  * Run **`stop.bat`**, or change `"port"` in `apps.json` (e.g. `5051` or `8123`) and re-run **`fix_firewall.bat`** and **`start.bat`**.
* **TV window doesn't appear**:
  * Check `server.log` in the application folder, or open `http://localhost:5050/` manually in Brave/Edge/Chrome.

---

## Reporting Issues on GitHub & Uploading Logs

If you run into a bug or connection problem, please report it on the repository's **Issues** tab on GitHub and include your log file so it can be diagnosed quickly.

### Step 1: Collect Your Log File
1. Open your SmartTV project folder.
2. Locate **`server.log`** (and **`server.log.old`** if it exists — logs rotate automatically above 400 KB).
3. If the problem happens while starting `start.bat` (for example, Python is missing or crashes before `server.py` starts), copy the text shown in the console window too.

### Step 2: Open a GitHub Issue & Upload Logs
1. Go to the project repository on GitHub and open the **Issues** tab.
2. Click **New issue** (select **Bug report** if templates are enabled).
3. Describe what happened, what you expected, and your environment:
   * Windows version (e.g., Windows 11)
   * How you launched it (`start.bat`, `start_silent.vbs`, or `SmartTV.exe`)
   * Browser used on PC (Brave / Edge / Chrome) and phone OS/browser
4. **Upload `server.log`**:
   * Drag and drop **`server.log`** directly into the GitHub issue description box (or click **Attach files** below the text box), **or**
   * Open `server.log` in Notepad and paste its contents inside a Markdown code block (` ``` `).

### Step 3: Privacy Checklist Before Submitting
* `server.log` is safe to share: the server automatically omits your 6-digit PIN, LAN IP address, full user paths, and typed remote text from `server.log`.
* **NEVER upload** **`state.json`** (contains your active PIN, signing secret, and session IDs).
* **NEVER upload** **`launcher-profile/`** or screenshots showing your active 6-digit PIN or QR code.
