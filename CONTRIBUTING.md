# Contributing

Bug reports, ideas and pull requests are welcome.

## Run it from source

Needs Windows and Python 3.11 or newer.

```powershell
pip install -r requirements.txt pytest
python app.py
python -m pytest -q
```

Quit an installed Share Shield from its tray icon first. Some tests open a small dummy window for a moment.

## Where things are

| File | What it does |
|---|---|
| `app.py` | Settings, hotkeys, the window and the tray icon |
| `mirror.py` | The "Private" panel and the live copy over each hidden window |
| `snip.py` | Your own screenshots while Sharing Mode is on |
| `updater.py` | Downloads and starts an update |
| `setup_installer.py` | The installer |

## Before you open a pull request

- Add a test for what you change, and make sure all tests pass.
- The app must never say a window is hidden when it isn't.
- No code may be injected into other apps.
