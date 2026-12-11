# Husnexa Share Shield

A small Windows tray app that keeps WhatsApp (and anything else you pick) blurred whenever you're screen sharing or giving remote access - Zoom, Google Meet, AnyDesk, RustDesk, FatimaDesk, or anything else - until **you** choose to show it.

| Sharing mode off | Sharing mode on |
|---|---|
| ![Sharing mode off](screenshots/sharing-off.jpg) | ![Sharing mode on](screenshots/sharing-on.jpg) |

## Why

Screen-sharing and remote-access tools give no signal to other programs that someone is watching. Rather than guess, Share Shield keeps your chosen apps blurred by default the moment you turn Sharing Mode on, and gives you simple keys to peek or reveal only what you choose - so you're protected no matter which tool is being used, and no matter whether this app can detect it.

No code is ever injected into WhatsApp or any other app. Share Shield only draws a blurred panel on top of the real window, following it wherever it goes.

## Features

- **Sharing Mode (F9)** - off by default; turn it on before you share, off when you're done.
- **Peek, hold to show (F8)** - hold the key down to see everything normally, let go and it blurs again.
- **Selective Reveal (F10)** - drag a box over just one chat to show only that part, while the rest stays blurred.
- **Physical-keyboard only** - a remote viewer who has control of your PC (AnyDesk, RustDesk, FatimaDesk) cannot press F8/F9/F10 on their end to unblur anything; only your own physical keyboard works, verified using Windows' own "injected input" flag.
- **Hide from sharing only, visible to me** *(experimental)* - uses Windows' own capture-exclusion API so a window stays visible to you while most modern screen-capture tools (Zoom/Meet/Teams) show it as hidden. Not guaranteed on every tool, which is why Sharing Mode's blur is the default, reliable protection. Windows only allows this for windows a program owns itself, so for WhatsApp and other apps' windows Share Shield automatically falls back to the blur.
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
