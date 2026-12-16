# Husnexa Share Shield

A small Windows tray app that keeps WhatsApp (and anything else you pick) blurred whenever you're screen sharing or giving remote access - Zoom, Google Meet, AnyDesk, RustDesk, FatimaDesk, or anything else - until **you** choose to show it.

| Sharing mode off | Sharing mode on, with live copy | Advanced settings |
|---|---|---|
| ![Sharing mode off](screenshots/settings-sharing-off.jpg) | ![Sharing mode on, with live copy](screenshots/settings-sharing-on.jpg) | ![Advanced settings](screenshots/settings-advanced.jpg) |

## Why

Screen-sharing and remote-access tools give no signal to other programs that someone is watching. Rather than guess, Share Shield keeps your chosen apps blurred by default the moment you turn Sharing Mode on, and gives you simple keys to peek or reveal only what you choose - so you're protected no matter which tool is being used, and no matter whether this app can detect it.

No code is ever injected into WhatsApp or any other app. Share Shield only draws a blurred panel on top of the real window, following it wherever it goes.

## Features

- **Sharing Mode (F9)** - off by default; turn it on before you share, off when you're done.
- **Peek, hold to show (F8)** - hold the key down to see everything normally, let go and it blurs again.
- **Selective Reveal (F10)** - drag a box over just one chat to show only that part, while the rest stays blurred.
- **Physical-keyboard only** - a remote viewer who has control of your PC (AnyDesk, RustDesk, FatimaDesk) cannot press F8/F9/F10 on their end to unblur anything; only your own physical keyboard works, verified using Windows' own "injected input" flag.
- **Live copy: clear for me, blurred for viewers** *(experimental)* - the window is blurred as usual, and on top of the blur Share Shield shows you a live copy of it that Windows hides from screen capture. You keep reading and using WhatsApp normally; Meet, Zoom, Teams, AnyDesk and RustDesk see the blur. Windows only lets a program hide its *own* windows from capture, which is why a copy is used instead of the real WhatsApp window. If Windows won't hide the copy (Windows 10 before version 2004), no copy is shown and the plain blur protects you.
- Runs quietly in the system tray, can start automatically with Windows, and lets you add your own list of apps and browser-tab keywords to protect.

## Install

1. Go to [Releases](../../releases) and download `HusnexaShareShield-Setup.exe`.
2. Run it and follow the installer.
3. Share Shield starts in the system tray. Press **F9** before you share your screen.

## Build from source

Requires Python 3.11+ on Windows.

```powershell
pip install -r requirements.txt
powershell -File build.ps1
```

This produces `dist\HusnexaShareShield.exe` (the app) and `dist\HusnexaShareShield-Setup.exe` (the installer).

## How it works

Share Shield enumerates your top-level windows and draws a click-through, acrylic-blurred overlay directly on top of any window matching your private-app list or your browser-tab keyword list, keeping it positioned and sized to match the real window as it moves. A low-level keyboard hook listens for F8/F9/F10, checking Windows' `LLKHF_INJECTED` flag on every keypress so that only genuine physical key presses - never a remote viewer's - can control it.

## Support

Questions, problems or ideas: email **[support@husnexa.pk](mailto:support@husnexa.pk)** or [open an issue](https://github.com/Husnexa/HusnexaShareShield/issues).

## License

MIT - see [LICENSE](LICENSE).

---

Made by **M.Husnan**
