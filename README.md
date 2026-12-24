# Husnexa Share Shield

[![Latest release](https://img.shields.io/github/v/release/Husnexa/Husnexa-Share-Shield?color=0a6cff)](https://github.com/Husnexa/Husnexa-Share-Shield/releases/latest)
[![Tests](https://github.com/Husnexa/Husnexa-Share-Shield/actions/workflows/tests.yml/badge.svg)](https://github.com/Husnexa/Husnexa-Share-Shield/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-0a6cff)](LICENSE)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0a6cff)

A small Windows tray app that hides WhatsApp (and anything else you pick) from screen sharing and remote access - Zoom, Google Meet, Teams, AnyDesk, RustDesk, FatimaDesk, or anything else - while **you** keep seeing and using it normally.

**[Download for Windows](https://github.com/Husnexa/Husnexa-Share-Shield/releases/latest/download/HusnexaShareShield-Setup.exe)** - free and open source.

![Share Shield demo: your screen keeps the chat, the meeting sees a Private panel](screenshots/demo.gif)

| Dashboard (light) | Dashboard (dark) |
|---|---|
| ![Dashboard, light theme](screenshots/dashboard-light.png) | ![Dashboard, dark theme](screenshots/dashboard-dark.png) |

| Apps to hide | Settings |
|---|---|
| ![Apps to hide](screenshots/apps-light.png) | ![Settings, dark theme](screenshots/settings-dark.png) |

## Why

Screen-sharing and remote-access tools give no signal to other programs that someone is watching. Rather than guess, Share Shield hides your chosen apps as soon as you turn Sharing Mode on, whichever tool is being used, and gives you simple keys to peek or reveal only what you choose. See [Limits](#limits) for what it can't hide.

No code is ever injected into WhatsApp or any other app. Share Shield only places its own windows on top of the real one.

## Features

- **Sharing Mode (F9)** - off by default; turn it on before you share, off when you're done.
- **Clear for you, hidden from viewers** - viewers see a plain "Private" panel over the window. Switch on **Live copy** on the Dashboard and you see a live copy of it that Windows keeps out of screen capture, so you keep reading, clicking and typing in WhatsApp as usual. With Live copy off you see the panel too.
- **An honest status** - the Dashboard and the tray icon show what is really covered. If a private window can't be hidden, or the shield is switched off, the app says so in red.
- **Pick what to hide with one switch** - WhatsApp, WhatsApp Beta, WhatsApp Business, Facebook, Messenger, Instagram, TikTok, Snapchat, Telegram, Discord, Signal, Gmail, Outlook, X, YouTube, LinkedIn, Threads, Reddit and Pinterest. A switched-on app is hidden both as the desktop app and as a browser tab.
- **Official logos** - every app in the list shows its own logo, and an app you add yourself shows its own program icon.
- **Your own apps and websites** - add any open app, or any website by a word from its tab title; they show up in the same list.
- **Peek, hold to show (F8)** - hold the key down to see everything normally, let go and it is hidden again.
- **Selective Reveal (F10)** - drag a box over just one chat to show only that part, while the rest stays hidden.
- **Your own screenshots stay clear** - Windows treats a screenshot like a screen share, so with Sharing Mode on, Win+Shift+S would only capture the "Private" panels. Share Shield takes the screenshot itself instead: drag a box (or click once for the whole screen) and you get the picture exactly as you see it, WhatsApp included, copied to the clipboard and saved in Pictures\Screenshots. The snip screen is hidden from capture, so viewers never see it. If the picture shows a hidden app while a remote-control app such as AnyDesk, RustDesk or TeamViewer is running, it is only saved to the folder and not copied, because those apps can pass your clipboard to the viewer. Works with Win+Shift+S and Print Screen.
- **Remote key presses are ignored** - remote tools normally send key presses that Windows marks as "injected", and F8/F9/F10 ignore those. The buttons in the Share Shield window still work with a mouse, so someone who controls your PC could click them: keep an eye on the screen while they do.
- **Light and dark theme** - light by default, dark in Settings, both in the Husnexa logo colors.
- **Updates from inside the app** - the app looks for a new version every hour and tells you once when there is one; one click downloads and installs it. If Sharing Mode is on, it waits until you turn it off.
- Runs quietly in the system tray, can start with Windows, and uses very little CPU and memory.

## Limits

Good to know before you rely on it:

- **Hidden windows only** - Alt+Tab, Task View and taskbar previews still show a small picture of the real window, and so do a browser's own tab previews. Small pop-up menus of a hidden app can show too.
- **Notifications** - only those of the WhatsApp and WhatsApp Beta apps are silenced while Sharing Mode is on. Notifications from browsers (WhatsApp Web included) and other apps still appear: turn on Do Not Disturb in Windows before you share.
- **Fast moves** - the panel follows its window many times a second. While you drag a window, or in the instant a private window or tab opens, a viewer may catch a brief glimpse.
- **Your screenshots** in Pictures\Screenshots show the hidden apps. If that folder is backed up online (OneDrive), so are they.
- **Peek and Selective Reveal** show the content to viewers as well, not just to you.

## Install

1. Download [`HusnexaShareShield-Setup.exe`](https://github.com/Husnexa/Husnexa-Share-Shield/releases/latest/download/HusnexaShareShield-Setup.exe) (all versions are on the [Releases](https://github.com/Husnexa/Husnexa-Share-Shield/releases) page).
2. Run it and follow the installer.
3. Share Shield starts in the system tray. Open it and switch on **Live copy** on the Dashboard if you want hidden windows to stay clear for you.
4. Press **F9** before you share your screen.

The live copy needs Windows 10 version 2004 or newer. On older Windows you see the "Private" panel too, just like viewers do.

## Build from source

Requires Python 3.11+ on Windows.

```powershell
pip install -r requirements.txt
powershell -File build.ps1
```

This produces `dist\HusnexaShareShield.exe` (the app) and `dist\HusnexaShareShield-Setup.exe` (the installer).

## How it works

Share Shield lists your top-level windows and finds the ones that match your list, by program name or by browser-tab title. On top of each it places two click-through windows that belong to it, so Windows moves and raises them together with it in one step: a "Private" panel, which screen capture sees, and above it a live copy (a DWM thumbnail, the same picture Alt+Tab uses) that is excluded from capture with `SetWindowDisplayAffinity`. A low-level keyboard hook listens for F8/F9/F10 (and, with Sharing Mode on, Win+Shift+S and Print Screen, whose picture it builds itself with `PrintWindow`) and checks Windows' `LLKHF_INJECTED` flag on every keypress and ignores the ones that are marked as injected, which is how remote tools normally send them.

## Support

Questions, problems or ideas: visit **[husnexa.pk](https://husnexa.pk)** or [open an issue](https://github.com/Husnexa/Husnexa-Share-Shield/issues).

See [CHANGELOG.md](CHANGELOG.md) for what changed in each version, and [CONTRIBUTING.md](CONTRIBUTING.md) if you want to help.

## License

MIT - see [LICENSE](LICENSE).

App logos in `logos/` come from [Simple Icons](https://simpleicons.org) (CC0). The brands and their logos belong to their owners; they are shown only to name the apps you can hide.

---

Made by **M.Husnan**
