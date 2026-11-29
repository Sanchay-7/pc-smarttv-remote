' Starts SmartTV with no console window (put a shortcut to this file in shell:startup to start with Windows).
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = folder
sh.Run """" & folder & "\start.bat"" silent", 0, False
