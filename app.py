"""
Husnexa Share Shield - keeps WhatsApp (and anything else you list) out of screen sharing and
remote viewing (Zoom, Google Meet, AnyDesk, RustDesk, FatimaDesk, or anything else).

Remote-access tools give no signal to other programs that a viewer has connected, so the app
doesn't guess: you turn Sharing Mode on (F9) before you share. While it is on, every window on
your list has a "Private" panel over it, which viewers see, and (with Live copy on) a copy above
that only the person at the PC sees - see mirror.py. F8 (held) shows everything, F10 one area.

No code is injected into WhatsApp or any other app. The app must never say "protected" when it
isn't: what the dashboard, tray icon and toasts say comes from what is really covered.

Runs in the system tray all the time and can start automatically with Windows.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import winreg

import updater

APP_NAME = "Husnexa Share Shield"
APP_ID = "HusnexaShareShield"
from version import VERSION  # noqa: E402 - single source shared with setup_installer.py
UPDATE_REPO = "Husnexa/Husnexa-Share-Shield"

LOCAL = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
APP_DIR = os.path.join(LOCAL, APP_ID)
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID

# The ready-made list shown as checkboxes: (name, its desktop app's program names, words in a
# browser tab's title). A ticked entry is hidden both as an app and as a browser tab.
PRESETS = [
    ("WhatsApp", ["WhatsApp.exe", "WhatsApp.Root.exe"], ["WhatsApp"]),
    ("WhatsApp Beta", ["WhatsApp.exe", "WhatsApp.Root.exe"], ["WhatsApp Beta"]),
    ("WhatsApp Business", ["WhatsApp.exe", "WhatsApp.Root.exe"], ["WhatsApp Business"]),
    ("Facebook", [], ["Facebook"]),
    ("Messenger", ["Messenger.exe"], ["Messenger"]),
    ("Instagram", [], ["Instagram"]),
    ("TikTok", [], ["TikTok"]),
    ("Snapchat", [], ["Snapchat"]),
    ("Telegram", ["Telegram.exe"], ["Telegram"]),
    ("Discord", ["Discord.exe"], ["Discord"]),
    ("Signal", ["Signal.exe"], []),
    ("Gmail", [], ["Gmail"]),
    ("Outlook", ["olk.exe", "OUTLOOK.EXE"], ["Outlook"]),
    ("X (Twitter)", [], ["/ X", "Twitter"]),
    ("YouTube", [], ["YouTube"]),
    ("LinkedIn", [], ["LinkedIn"]),
    ("Threads", [], ["Threads"]),
    ("Reddit", [], ["Reddit"]),
    ("Pinterest", [], ["Pinterest"]),
]

# Entries told apart by the window's title, because they share a program: name -> (the title
# must contain, words the title must not contain).
SPLIT_BY_TITLE = {
    "WhatsApp": (None, ("whatsapp beta", "whatsapp business")),
    "WhatsApp Beta": ("whatsapp beta", ()),
    "WhatsApp Business": ("whatsapp business", ()),
}

DEFAULTS = {
    "enabled": True,
    "sharing_mode": False,
    "capture_exclude": True,    # "Live copy" on the Dashboard: hidden windows stay clear for the user
    "blur_strength": 150,
    "theme": "light",           # look of the settings window: "light" or "dark"
    "presets": ["WhatsApp", "WhatsApp Beta", "WhatsApp Business", "Facebook", "Messenger", "Instagram", "TikTok", "Snapchat",
                "Telegram", "Discord", "Signal", "Gmail"],
    # The user's own extras (Advanced settings). They show in the tick list too; "off" holds
    # the ones whose tick is removed.
    "private_processes": [],
    "off": [],
    "browser_processes": ["chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe"],
    "private_title_keywords": [],
}

# ------------------------------------------------------------------ Win32 plumbing

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.IsWindow.argtypes = [wt.HWND]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetWindow.restype = wt.HWND
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetParent.restype = wt.HWND
user32.GetParent.argtypes = [wt.HWND]
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.DWORD, ctypes.c_ubyte, wt.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
user32.MonitorFromPoint.restype = ctypes.c_void_p
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wt.DWORD]
EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x4, 0x10, 0x40
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x80, 0x08000000, 0x80000, 0x20
LWA_ALPHA = 0x2
GW_HWNDPREV = 3
DWMWA_EXTENDED_FRAME_BOUNDS = 9
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79
VK_S, VK_SNAPSHOT = 0x53, 0x2C
VK_LWIN, VK_RWIN = 0x5B, 0x5C
VK_SHIFT = 0x10
VK_MASK = 0xE8          # unassigned key: tapped so a swallowed Win+key doesn't open Start
KEYEVENTF_KEYUP = 0x2


def _key_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _tap_mask_key():
    user32.keybd_event(VK_MASK, 0, 0, 0)
    user32.keybd_event(VK_MASK, 0, KEYEVENTF_KEYUP, 0)

# WDA_EXCLUDEFROMCAPTURE: a window with this display affinity renders as normal on the real,
# physical screen but shows up black/excluded in most screen-capture APIs (Windows Graphics
# Capture, used by Zoom/Meet/Teams "optimize screen share", and DXGI Desktop Duplication).
# Best-effort only - older GDI-based capture, or a remote-desktop tool that mirrors the raw
# framebuffer/driver instead of using a capture API, may not honor it. Keep the blur-overlay
# mode as the reliable default; this is an opt-in extra for people who want WhatsApp visible
# to themselves while sharing.
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

# ---- real (physical) vs remote/software-injected keypress -------------------------------
# A remote-control tool (AnyDesk, RustDesk, FatimaDesk, Zoom/Meet remote control, etc.) delivers
# keystrokes to Windows the same way any other program does: through SendInput. Windows marks
# every such keystroke with the "injected" flag before any app ever sees it. A keypress that
# comes from the user's own physical keyboard never carries that flag. We use that one, genuine
# OS-level fact to make sure only the person sitting at this PC can toggle Sharing Mode / Peek -
# a remote viewer pressing the same key on their end cannot turn the blur off.
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_SYSKEYDOWN = 0x100, 0x104
WM_KEYUP, WM_SYSKEYUP = 0x101, 0x105
WM_QUIT = 0x12
LLKHF_INJECTED, LLKHF_LOWER_IL_INJECTED = 0x10, 0x2

# Windows per-app toast-notification AUMIDs we know how to mute while Sharing Mode is on.
NOTIFICATION_AUMIDS = [
    "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",       # WhatsApp
    "5319275A.51895FA4EA97F_cv1g1gvanyjgm!App",         # WhatsApp Beta
]
NOTIF_SETTINGS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"


def set_app_notifications(aumid, enabled):
    """Flip Windows' own per-app toast-notification switch for one AUMID.
    Returns the previous "Enabled" value (1/0) so callers can restore it, or
    None if it couldn't be read/changed (app not installed, key missing, etc.)."""
    path = NOTIF_SETTINGS_KEY + "\\" + aumid
    try:
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS)
    except OSError:
        return None
    try:
        try:
            prev, _ = winreg.QueryValueEx(key, "Enabled")
        except FileNotFoundError:
            prev = 1
        winreg.SetValueEx(key, "Enabled", 0, winreg.REG_DWORD, 1 if enabled else 0)
        return prev
    except OSError:
        return None
    finally:
        winreg.CloseKey(key)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
user32.CallNextHookEx.restype = ctypes.c_long
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def monitor_work_rect_at_cursor():
    """The work-area rect of whichever monitor the mouse is on right now - so things like the
    F9 toast land on the screen the user is actually looking at, not always the primary one."""
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hmon = user32.MonitorFromPoint(pt, wt.DWORD(2))  # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    return 0, 0, sw, sh


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


_exe_cache = {}      # (hwnd, pid) -> (program name, when to ask again or None)


def _exe_name(hwnd):
    """The program a window belongs to. Remembered per window, not per process id alone: Windows
    gives the id of a closed program to a new one, and WhatsApp must not be taken for it."""
    import psutil
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    key = (hwnd, pid.value)
    name, again = _exe_cache.get(key, (None, 0))
    if name is None or (again is not None and time.monotonic() >= again):
        try:
            name, again = psutil.Process(pid.value).name(), None
        except Exception:
            name = ""
        if not name:
            again = time.monotonic() + 1      # couldn't tell: ask again soon, never settle for it
        _exe_cache[key] = (name, again)
    return name


def list_windows(skip):
    """Visible top-level windows, excluding this app's own: (hwnd, title, exe, minimized)."""
    out = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or hwnd in skip:
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        t = _title(hwnd)
        if not t:
            return True
        out.append((hwnd, t, _exe_name(hwnd), bool(user32.IsIconic(hwnd))))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    seen = {w[0] for w in out}
    for key in [k for k in _exe_cache if k[0] not in seen]:
        del _exe_cache[key]                   # window gone: its handle may be reused as well
    return out


def is_private(cfg, title, exe):
    """Should this window be hidden: a ticked entry of the list, or one of the user's own
    (Advanced settings) that is not unticked. Browser windows go by their tab title."""
    tl, el = title.lower(), exe.lower()
    browser = el in {p.lower() for p in cfg["browser_processes"]}
    off = {o.lower() for o in cfg.get("off", [])}
    if el in {p.lower() for p in cfg["private_processes"]} and el not in off:
        return True
    if browser and any(k and k.lower() not in off and k.lower() in tl for k in cfg["private_title_keywords"]):
        return True
    ticked = set(cfg.get("presets", []))
    for name, exes, kws in PRESETS:
        if name not in ticked:
            continue
        need, avoid = SPLIT_BY_TITLE.get(name, (None, ()))
        if (need and need not in tl) or any(a in tl for a in avoid):
            continue
        if el in {e.lower() for e in exes}:
            return True
        if browser and any(k.lower() in tl for k in kws):
            return True
    return False


# ------------------------------------------------------------------ settings

def _read_settings(path):
    # utf-8-sig tolerates a BOM (e.g. if the file was hand-edited by a tool that writes one)
    with open(path, "r", encoding="utf-8-sig") as f:
        saved = json.load(f)
    if not isinstance(saved, dict):
        raise ValueError("not a settings file")
    return saved


def _clean_settings(saved):
    """`saved` without values of the wrong kind (a damaged or hand-edited file). One such value
    would otherwise stop every window from being hidden."""
    out = {}
    for key, value in saved.items():
        if key == "muted_notifications":
            if isinstance(value, dict):
                out[key] = {k: v for k, v in value.items() if isinstance(v, int)}
            continue
        default = DEFAULTS.get(key)
        if isinstance(default, list):
            if isinstance(value, list):
                out[key] = [v for v in value if isinstance(v, str)]
        elif key not in DEFAULTS or type(value) is type(default):
            out[key] = value
    return out


def load_settings():
    """The saved settings; from the backup copy if the file is damaged. "settings_problem" (not
    saved) tells the app to warn the user when something was lost."""
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["whatsapp_split"] = True
    raw, problem = None, False
    for path in (SETTINGS_PATH, SETTINGS_PATH + ".bak"):
        try:
            raw = _read_settings(path)
            break
        except FileNotFoundError:
            if path == SETTINGS_PATH:
                return cfg                    # first start
        except Exception:
            problem = path == SETTINGS_PATH
    if raw is None:
        cfg["settings_problem"] = True
        return cfg
    saved = _clean_settings(raw)
    if problem or saved != raw:
        cfg["settings_problem"] = True
    cfg.update(saved)
    if "presets" not in raw and ("private_processes" in saved or "private_title_keywords" in saved):
        _move_to_presets(cfg)
    # WhatsApp Beta and Business got their own ticks; they used to be hidden under "WhatsApp".
    if "presets" in saved and "whatsapp_split" not in saved and "WhatsApp" in cfg["presets"]:
        for name in ("WhatsApp Business", "WhatsApp Beta"):
            if name not in cfg["presets"]:
                cfg["presets"].insert(cfg["presets"].index("WhatsApp") + 1, name)
    return cfg


def _move_to_presets(cfg):
    """Settings from before the checkbox list kept everything in two plain lists. Tick each
    ready-made entry found there and leave only the user's own extras in the lists, so
    un-ticking an entry really stops hiding it."""
    procs = {p.lower() for p in cfg["private_processes"]}
    words = {k.lower() for k in cfg["private_title_keywords"]}
    cfg["presets"] = [name for name, exes, kws in PRESETS
                      if any(e.lower() in procs for e in exes) or any(k.lower() in words for k in kws)]
    known_exes = {e.lower() for _, exes, _ in PRESETS for e in exes}
    known_words = {k.lower() for _, _, kws in PRESETS for k in kws}
    cfg["private_processes"] = [p for p in cfg["private_processes"] if p.lower() not in known_exes]
    cfg["private_title_keywords"] = [k for k in cfg["private_title_keywords"] if k.lower() not in known_words]


def save_settings(cfg):
    """Written to a new file that then replaces the old one, so a crash or power cut halfway
    never leaves half a file. A second copy is kept for load_settings()."""
    text = json.dumps({k: v for k, v in cfg.items() if k != "settings_problem"}, indent=2)
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        for path in (SETTINGS_PATH, SETTINGS_PATH + ".bak"):
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(path + ".tmp", path)
    except Exception:
        pass


def _version_tuple(v):
    v = v.strip().lstrip("vV")
    out = []
    for part in v.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


PROBLEM_AFTER = 0.7                     # seconds a private window may stay uncovered before the alarm
UPDATE_RECHECK = 3600                   # seconds between checks once one has succeeded
UPDATE_RETRY = (60, 300, 900, 1800)     # waits after 1, 2, 3, 4+ failed checks in a row


def check_for_update():
    """Hits GitHub's releases API - a plain network call, so this must only ever run on a
    background thread, never the Tk main thread. Returns (tag, release_url, installer) if the
    latest GitHub release is newer than this build - installer is (download_url, size) of its
    Setup.exe, or None if it has none - None if this build is up to date, and False if
    the check itself failed (offline, timed out, rate-limited, repo renamed) - so the caller
    can try again soon instead of taking a failure for "no update". Never raises."""
    url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": APP_ID})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = data.get("tag_name", "")
        html_url = data.get("html_url") or f"https://github.com/{UPDATE_REPO}/releases/latest"
        if not tag:
            return False
        if _version_tuple(tag) > _version_tuple(VERSION):
            return tag, html_url, updater.installer_asset(data, UPDATE_REPO)
        return None
    except Exception:
        return False


def update_check_loop(on_update, stop, sleep=None):
    """Checks for an update at start, then every UPDATE_RECHECK seconds for as long as the app
    runs (it can stay open for days). A failed check is retried sooner, backing off through
    UPDATE_RETRY, so one bad moment at startup no longer hides an update until the next
    restart. on_update(tag, url, installer) is called every time a newer release is found."""
    sleep = sleep or stop.wait
    fails = 0
    while not stop.is_set():
        result = check_for_update()
        if result is False:
            delay = UPDATE_RETRY[min(fails, len(UPDATE_RETRY) - 1)]
            fails += 1
        else:
            fails = 0
            delay = UPDATE_RECHECK
            if result:
                on_update(*result)
        sleep(delay)


def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    py = sys.executable
    pyw = py[:-10] + "pythonw.exe" if py.lower().endswith("python.exe") else py
    return f'"{pyw}" "{os.path.abspath(__file__)}" --background'


def startup_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except OSError:
        return False


def set_startup(on):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_ID)
                except OSError:
                    pass
    except OSError:
        pass
    return startup_enabled()


# ------------------------------------------------------------------ blur overlay (per target window)

class Shield:
    def __init__(self, root):
        self.cfg = load_settings()
        self.root = root
        self.skip = set()          # our own window handles - never touch/blur these
        self.paused = False        # F8 toggles this: True = show everything normally (peek)
        self._peek_held = False    # peeking because F8 is held down (not from the button or tray)
        self._peek_seen = False    # ...and Windows confirmed the key is down
        self.covered = 0           # private windows whose panel really is on screen
        self.problem = False       # a private window is open that could not be covered
        self._missing_since = None
        self._hook_thread = None   # listens for the hotkeys, see install_hotkeys()
        self._hook_tid = 0
        self._hook_cb = None       # keep the ctypes callback alive (GC would crash the hook)
        self._keys_down = set()    # physical keys currently held - stops auto-repeat re-firing
        # Actions queued by the keyboard hook, the tray menu thread and the "show window" event
        # thread, run later on the Tk main thread. SimpleQueue so other threads can add safely.
        self._pending = queue.SimpleQueue()
        self._muted_notifications = {}  # aumid -> previous Enabled value, while sharing mode is on
        self.reveal_rect = None    # (x,y,w,h) screen rect picked with F10 - stays uncovered
        self._selecting = False    # a Selective Reveal drag-selection is currently on screen
        self.covers = None         # mirror.Covers: the panels and live copies, started on first use
        self.live_showing = 0      # private windows whose live copy is on screen right now
        self.tray = None           # assigned by main() once the tray icon exists
        self.hook_ok = False       # set by install_hotkeys() - False means F8/F9/F10 do nothing
        self.update_info = None    # (tag, url, installer) once a background check finds a newer release
        self._update_toasted = False
        # in-app update: None, ("downloading", fraction), ("ready", path), ("installing",) or ("failed",)
        self.update_state = None
        self._checking_update = False   # a tray "Check for Updates" is running
        self._announced = None     # the release the user has already been told about
        self._snipping = False          # the user's own screenshot overlay is open (snip.py)
        self.closing = False       # set while handing over to the installer - stop protecting
        # The user's own Enabled values from before Sharing Mode muted them live inside cfg so
        # they are written to settings.json: if the app is closed, killed or the PC restarts
        # while Sharing Mode is on, the next run still knows what to restore - instead of
        # reading back its own "muted" value and leaving notifications off for good.
        self._muted_notifications = self.cfg.setdefault("muted_notifications", {})
        # Re-apply the mute if Sharing Mode was left on, or restore notifications if a saved
        # mute is left over with Sharing Mode off.
        if self.cfg.get("sharing_mode", False) or self._muted_notifications:
            self._apply_notification_mute(self.cfg.get("sharing_mode", False))

    def protecting(self):
        """Sharing Mode is on and the shield is not switched off."""
        return bool(self.cfg["enabled"] and self.cfg.get("sharing_mode", False))

    def toggle_enabled(self):
        self.cfg["enabled"] = not self.cfg["enabled"]
        save_settings(self.cfg)
        self._update_tray()

    def toggle_sharing_mode(self):
        if not self.cfg["enabled"]:
            # Nothing would be hidden, so never answer F9 with "ON".
            self.show_toast("NOT protected - the shield is switched off. Switch it on in Share Shield first.",
                            RED, 5000)
            self._update_tray()
            return
        self.cfg["sharing_mode"] = not self.cfg.get("sharing_mode", False)
        self.paused = False
        self.reveal_rect = None
        save_settings(self.cfg)
        self._apply_notification_mute(self.cfg["sharing_mode"])
        on = self.cfg["sharing_mode"]
        self.show_toast("Sharing Mode: ON - hiding now" if on else "Sharing Mode: OFF",
                         GREEN if on else MUTED2)
        self._update_tray()

    def show_toast(self, text, color, ms=1500):
        """A small corner notification near the tray clock, gone on its own - so F9 always
        gives you an immediate, obvious yes/no answer about whether it actually toggled."""
        import tkinter as tk
        mx, my, mw, mh = monitor_work_rect_at_cursor()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=CARD)
        w = 250 if len(text) <= 50 else 360
        label = tk.Label(win, text=text, bg=CARD, fg=color, font=("Segoe UI", 11, "bold"),
                         wraplength=w - 20, justify="center")
        label.pack(expand=True, fill="both", padx=6, pady=6)
        h = max(56, label.winfo_reqheight() + 12)     # room for every line of a longer message
        win.geometry(f"{w}x{h}+{mx + mw - w - 16}+{my + mh - h - 16}")
        win.after(ms, win.destroy)

    def _update_tray(self):
        if self.tray is None:
            return
        try:
            from icon import make_image
            on = self.protecting() and not self.problem
            self.tray.icon = make_image(64, badge=("on" if on else "off"))
            self.tray.title = f"{APP_NAME} - {self.tray_state()}"
        except Exception:
            pass

    def tray_state(self):
        if not self.cfg["enabled"]:
            return "shield switched off"
        if not self.protecting():
            return "Sharing Mode off"
        return "NOT fully protected" if self.problem else "Sharing Mode ON"

    def _apply_notification_mute(self, mute):
        if mute:
            for aumid in NOTIFICATION_AUMIDS:
                prev = set_app_notifications(aumid, enabled=False)
                # Keep the value saved by an earlier run: what the registry holds now may be
                # our own mute, not the user's choice.
                if prev is not None and aumid not in self._muted_notifications:
                    self._muted_notifications[aumid] = prev
        else:
            for aumid, prev in list(self._muted_notifications.items()):
                set_app_notifications(aumid, enabled=bool(prev))
            self._muted_notifications.clear()
        save_settings(self.cfg)

    def toggle_peek(self):
        self.paused = not self.paused
        self._peek_held = False
        if self.paused:
            self.reveal_rect = None   # full peek shows everything - a partial hole is redundant

    def _set_peek(self, on):
        """F8 is hold-to-peek on the physical keyboard: visible only while actually held down."""
        self.paused = on
        self._peek_held = on
        self._peek_seen = False
        if on:
            self.reveal_rect = None

    def _check_peek_key(self):
        """Let go of a peek whose key-up never reached the hook: Windows doesn't report keys
        released on the lock screen (F8 held, then Win+L), and the peek must not stay on."""
        if self.paused and self._peek_held:
            if _key_down(VK_F8):
                self._peek_seen = True
            elif self._peek_seen:
                self._set_peek(False)

    def toggle_reveal_select(self):
        if self.reveal_rect is not None:
            self.reveal_rect = None   # already showing a chosen area - F10 again re-covers it
            return
        if not self._selecting:
            self.start_area_selection()

    def start_area_selection(self):
        import tkinter as tk
        self._selecting = True
        sx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        sy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        sw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        sh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-alpha", 0.25)
        win.attributes("-topmost", True)
        win.configure(bg="black")
        win.geometry(f"{sw}x{sh}+{sx}+{sy}")
        canvas = tk.Canvas(win, bg="black", highlightthickness=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        hint = tk.Label(canvas, text="Drag a box over the chat you want to show - Esc to cancel",
                         bg="#1d2026", fg="white", font=("Segoe UI", 10))
        hint.place(x=sw // 2, y=24, anchor="n")
        state = {"x0": None, "y0": None, "rect": None}

        def on_down(e):
            state["x0"], state["y0"] = e.x, e.y
            state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="#6fe39a", width=2)

        def on_drag(e):
            if state["rect"] is not None:
                canvas.coords(state["rect"], state["x0"], state["y0"], e.x, e.y)

        def finish(rect):
            try:
                win.destroy()
            except Exception:
                pass
            self._selecting = False
            self.reveal_rect = rect

        def on_up(e):
            x0, y0, x1, y1 = state["x0"], state["y0"], e.x, e.y
            if x0 is None or abs(x1 - x0) < 6 or abs(y1 - y0) < 6:
                finish(None)
                return
            rx, ry = min(x0, x1) + sx, min(y0, y1) + sy
            rw, rh = abs(x1 - x0), abs(y1 - y0)
            finish((rx, ry, rw, rh))

        canvas.bind("<ButtonPress-1>", on_down)
        canvas.bind("<B1-Motion>", on_drag)
        canvas.bind("<ButtonRelease-1>", on_up)
        win.bind("<Escape>", lambda e: finish(None))
        win.focus_force()

    def check_update_now(self):
        """Tray "Check for Updates": ask GitHub right now on a background thread and answer
        inside the app (a toast, and the settings window with its Download button when there is
        an update) - never by opening the website."""
        if self._checking_update:
            return
        self._checking_update = True
        self.show_toast("Checking for updates...", MUTED)

        def work():
            try:
                result = check_for_update()
            except Exception:
                result = False
            if result:
                self.set_update(*result)
            self._pending.put(("update_checked", result))   # answered on the Tk thread

        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, result):
        self._checking_update = False
        if result:
            self._announced = result[0]
            self.show_toast(f"Update {result[0]} available - press Download", ACCENT)
            self.root.deiconify()
            self.root.lift()
        elif result is None:
            self.show_toast(f"You have the latest version ({VERSION})", GREEN)
        else:
            self.show_toast("Couldn't check for updates - is the internet on?", AMBER)

    def set_update(self, tag, url, installer):
        """Update-check thread: a newer release was found. A new tag clears a failed attempt."""
        if self.update_info is None or self.update_info[0] != tag:
            if self.update_state == ("failed",):
                self.update_state = None
        self.update_info = (tag, url, installer)

    def announce_update(self):
        """Say once that a newer release was found: the window is usually closed, and its blue bar
        with it. Never while Sharing Mode is on, where viewers would see the message too."""
        if (not self.update_info or self.update_info[0] == self._announced or self._checking_update
                or self.update_state or self._snipping or self.protecting()):
            return
        self._announced = self.update_info[0]
        self.show_toast(f"Update {self._announced} is available - open Share Shield to install it", ACCENT, 7000)

    def start_update(self):
        """The Download button: fetch the new installer in the background and run it. Falls back
        to the release page when that isn't possible (running from source, no installer on the
        release, or an earlier attempt failed)."""
        if not self.update_info or (self.update_state and self.update_state[0] in
                                    ("downloading", "ready", "installing")):
            return
        tag, url, installer = self.update_info
        if not installer or not updater.can_self_update() or self.update_state == ("failed",):
            webbrowser.open(url)
            return
        self.update_state = ("downloading", 0.0)

        def work():
            try:
                path = updater.download(installer[0], installer[1], tag,
                                        lambda f: setattr(self, "update_state", ("downloading", f)), APP_ID)
                self.update_state = ("ready", path)
            except Exception:
                self.update_state = ("failed",)

        threading.Thread(target=work, daemon=True).start()

    def can_install_update(self):
        """Installing restarts the app, which uncovers everything for a moment - never while the
        user may be sharing."""
        return not self.protecting()

    def finish_update(self):
        """Tk thread, once the installer is downloaded: undo everything this app changed (muted
        notifications, blur panels, live copies) before the installer stops it, start the
        installer, then quit. The installer starts the new version when it's done."""
        path = self.update_state[1]
        self.update_state = ("installing",)
        self.closing = True
        try:
            self.release_all()
            updater.run_installer(path, os.path.dirname(sys.executable), startup_enabled())
        except Exception:
            self.closing = False
            self.update_state = ("failed",)
            return
        self.root.after(1500, self.root.destroy)

    def release_all(self):
        """Full cleanup - called on app exit so nothing is left muted/copied/blurred."""
        self._apply_notification_mute(False)
        if self.covers:
            self.covers.stop()
            self.covers = None

    def install_hotkeys(self):
        # The hook lives on its own thread that does nothing else. Windows silently removes a hook
        # that answers too slowly, and on the Tk thread a screenshot could hold it up; F9 would
        # then stop working without a word. The callback must never touch Tk: it only notes keys
        # and queues actions, which tick_loop() runs later on the Tk thread.
        def proc(nCode, wParam, lParam):
            if nCode == 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
                info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = info.vkCode
                down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                injected = bool(info.flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED))
                if not down:
                    self._keys_down.discard(vk)
                    if not injected and vk == VK_F8:
                        self._pending.put("peek_off")
                else:
                    # Windows re-sends WM_KEYDOWN repeatedly while a key is held (auto-repeat).
                    # Only act on the very first down-event for this key, not every repeat.
                    if not injected and self._is_snip_key(vk):
                        # The user's own screenshot while Sharing Mode is on: Windows would
                        # capture the grey Private panels, so this app takes it instead (snip.py).
                        # The key is swallowed so Windows' own snip doesn't start as well.
                        if vk not in self._keys_down:
                            self._pending.put("snip")
                            self._keys_down.add(vk)
                        _tap_mask_key()   # so letting go of Win doesn't open the Start menu
                        return 1
                    if not injected and vk not in self._keys_down:
                        if vk == VK_F9:
                            self._pending.put("sharing")
                        elif vk == VK_F8:
                            self._pending.put("peek_on")
                        elif vk == VK_F10:
                            self._pending.put("reveal")
                    self._keys_down.add(vk)
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._hook_cb = HOOKPROC(proc)
        ready = threading.Event()

        def listen():
            msg = wt.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # creates the message queue
            self._hook_tid = kernel32.GetCurrentThreadId()
            hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_cb, None, 0)
            self.hook_ok = bool(hook)
            ready.set()
            if not hook:
                return
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass                    # the hook is called from inside GetMessage
            finally:
                self.hook_ok = False
                user32.UnhookWindowsHookEx(hook)

        self._hook_thread = threading.Thread(target=listen, name="hotkeys", daemon=True)
        self._hook_thread.start()
        ready.wait(5)

    def _is_snip_key(self, vk):
        """Win+Shift+S or Print Screen, while the shield is actually hiding something."""
        if not (self.cfg["enabled"] and self.cfg.get("sharing_mode", False) and not self.paused):
            return False
        if vk == VK_SNAPSHOT:
            return True
        # Asked from Windows, not from _keys_down: after Win+L the hook never sees Win go up.
        return vk == VK_S and (_key_down(VK_LWIN) or _key_down(VK_RWIN)) and _key_down(VK_SHIFT)

    def start_snip(self):
        """Tk thread: take the picture (hidden windows included, see snip.py) and open the snip
        overlay; the result goes to the clipboard and Pictures\\Screenshots."""
        if self._snipping:
            return
        self._snipping = True
        try:
            import snip
            targets = [h for h, t, e, m in list_windows(self.skip)
                       if not m and is_private(self.cfg, t, e)]
            private = snip.visible_rects(targets)
            shot, origin = snip.grab(targets)
        except Exception:
            self._snipping = False
            self.show_toast("Couldn't take the screenshot", AMBER)
            return

        def done(img, box=None):
            self._snipping = False
            if img is None:
                return
            # Remote-control apps pass the clipboard on to the viewer. A picture that shows a
            # hidden window must not get out that way.
            shows_private = snip.overlaps(box, origin, private)
            tool = snip.remote_tool_running() if shows_private else None
            try:
                copied = not tool and snip.to_clipboard(img, stay_here=shows_private)
            except Exception:
                copied = False
            try:
                snip.save(img)
                saved = True
            except Exception:
                saved = False
            where = "Pictures\\Screenshots"
            if tool:
                self.show_toast(f"Saved in {where}. Not copied: {tool} is running and could pass the "
                                "clipboard to the viewer." if saved else "Couldn't save the screenshot", AMBER, 5000)
            elif copied and saved:
                self.show_toast(f"Screenshot copied - also saved in {where}", GREEN)
            elif saved:
                self.show_toast(f"Saved in {where}, but couldn't copy it", AMBER, 3000)
            elif copied:
                self.show_toast("Screenshot copied, but couldn't save the file", AMBER, 3000)
            else:
                self.show_toast("Couldn't save the screenshot", AMBER, 3000)

        try:
            snip.open_overlay(self.root, shot, origin, done)
        except Exception:
            self._snipping = False

    def remove_hotkeys(self):
        if self._hook_thread and self._hook_thread.is_alive():
            user32.PostThreadMessageW(self._hook_tid, WM_QUIT, 0, 0)
            self._hook_thread.join(2)
        self._hook_thread = None

    def run_pending_hotkey_actions(self):
        """Called from tick_loop (main thread, outside any hook) - safe to touch Tk here."""
        while True:
            try:
                action = self._pending.get_nowait()
            except queue.Empty:
                return False
            try:
                if action == "sharing":
                    self.toggle_sharing_mode()
                elif action == "peek_on":
                    self._set_peek(True)
                elif action == "peek_off":
                    self._set_peek(False)
                elif action == "peek_toggle":
                    self.toggle_peek()
                elif action == "reveal":
                    self.toggle_reveal_select()
                elif action == "snip":
                    self.start_snip()
                elif action == "toggle_enabled":
                    self.toggle_enabled()
                elif action == "show":
                    self.root.deiconify()
                    self.root.lift()
                elif action == "update":
                    self.start_update()
                elif action == "check_update":
                    self.check_update_now()
                elif isinstance(action, tuple) and action[0] == "update_checked":
                    self._update_checked(action[1])
                elif action == "quit":
                    self.root.destroy()
                    return True
            except Exception:
                pass

    def _report_missing(self, missing, now=None):
        """missing: a private window is open but not covered. New covers take a frame or two, so
        only a gap that stays is a problem; then say so everywhere, loudly."""
        now = time.monotonic() if now is None else now
        if not missing:
            self._missing_since = None
        elif self._missing_since is None:
            self._missing_since = now
        problem = bool(missing) and now - self._missing_since >= PROBLEM_AFTER
        if problem != self.problem:
            self.problem = problem
            self._update_tray()
            if problem:
                self.show_toast("NOT fully protected - a private app could not be hidden. "
                                "Stop sharing or close it.", RED, 6000)

    def safe_tick(self):
        """tick(), and an honest status if it fails."""
        try:
            self.tick()
        except Exception:
            self.covered = self.live_showing = 0
            self._report_missing(self.protecting() and not self.paused)

    def tick(self):
        if self.closing:
            return
        self._check_peek_key()
        active = self.protecting() and not self.paused

        if not active:
            # Nothing to protect right now - skip the EnumWindows pass entirely rather than
            # running it every 50ms for no reason, which matters since this runs all day.
            if self.covers:
                self.covers.cover((), False)
            self.covered = 0
            self.live_showing = 0
            self._report_missing(False)
            return

        # Each private window gets a "Private" panel (what screen sharing sees) and, with live
        # copy on, a copy only the person at the PC sees. Both are owned by the window, so
        # Windows raises them together with it. See mirror.py.
        if self.covers is None or not self.covers.alive():
            from mirror import Covers
            self.covers = Covers(lambda title, exe: is_private(self.cfg, title, exe))
        browsers = {p.lower() for p in self.cfg["browser_processes"]}
        wanted, on_screen, watch = set(), set(), {}
        for hwnd, title, exe, minimized in list_windows(self.skip):
            if is_private(self.cfg, title, exe):
                wanted.add(hwnd)       # minimized ones too, so they are covered as they come back
                if not minimized:
                    on_screen.add(hwnd)
            elif exe.lower() in browsers:
                watch[hwnd] = (title, exe)
        live = self.cfg.get("capture_exclude", False)
        done = self.covers.covered()
        self.covers.cover(wanted, live, self.reveal_rect, watch)
        self.live_showing = self.covers.copies_showing() if live else 0
        self.covered = len(on_screen & done)
        self._report_missing(bool(on_screen - done))


# ------------------------------------------------------------------ UI
# Sidebar design in the logo's colors (electric blue + silver): Dashboard, Apps to hide,
# Websites, Hotkeys, Settings. Light theme by default, dark theme in Settings. Only the look
# lives here - everything it switches calls the same Shield methods as before.

THEMES = {
    "light": dict(BG="#f4f6fa", SIDE="#ffffff", CARD="#ffffff", LINE="#e3e8ef", TEXT="#1a2230",
                  MUTED="#5f6b7d", MUTED2="#8a94a3", ACCENT="#0a6cf0", ACCENT_HOVER="#2b80f5",
                  ACCENT_SOFT="#e8f1ff", ACCENT_TEXT="#0a5fd6", HERO="#e9f2ff", HERO_LINE="#c9dcfb",
                  FIELD="#f1f4f8", OFF="#cdd3dc", HOVER="#f0f3f8", GREEN="#16a34a", AMBER="#d97706",
                  RED="#dc2626"),
    "dark": dict(BG="#0b0f17", SIDE="#0e131d", CARD="#141a26", LINE="#222b3a", TEXT="#e6ebf2",
                 MUTED="#8d97a8", MUTED2="#6b7587", ACCENT="#1a8cff", ACCENT_HOVER="#3d9eff",
                 ACCENT_SOFT="#10223d", ACCENT_TEXT="#5fb0ff", HERO="#0f1a2b", HERO_LINE="#1d3b63",
                 FIELD="#1a2130", OFF="#2c3443", HOVER="#1a2130", GREEN="#4ade80", AMBER="#fbbf24",
                 RED="#f87171"),
}


def apply_theme(name):
    """Sets the module's color names (BG, CARD, ACCENT...) to the chosen theme."""
    globals().update(THEMES.get(name, THEMES["light"]))


apply_theme("light")
MAKER = "M.Husnan"

# Each app's own color, for its badge when no logo file is shipped (logos/<name>.png).
BRAND = {"WhatsApp": "#25d366", "WhatsApp Beta": "#25d366", "WhatsApp Business": "#128c7e",
         "Facebook": "#1877f2", "Messenger": "#0084ff", "Instagram": "#e1306c", "TikTok": "#111111",
         "Snapchat": "#f7d900", "Telegram": "#26a5e4", "Discord": "#5865f2", "Signal": "#3a76f0",
         "Gmail": "#ea4335", "Outlook": "#0078d4", "X (Twitter)": "#111111", "YouTube": "#ff0000",
         "LinkedIn": "#0a66c2", "Threads": "#111111", "Reddit": "#ff4500", "Pinterest": "#e60023"}
_LOGOS = {}


def _exe_path(exe):
    """Full path of a running program with this file name (e.g. Slack.exe), or None."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            if (p.info["name"] or "").lower() == exe.lower() and p.info["exe"]:
                return p.info["exe"]
    except Exception:
        pass
    return None


def exe_icon_png(exe):
    """The program's own icon (the one Windows shows for it), saved once as a PNG in the
    settings folder so it is still there after the program is closed. None if not found."""
    folder = os.path.join(APP_DIR, "icons")
    out = os.path.join(folder, "".join(ch for ch in exe.lower() if ch.isalnum() or ch in "._-") + ".png")
    if os.path.exists(out):
        return out
    path = _exe_path(exe)
    if not path:
        return None
    try:
        from PIL import Image
        shell32, gdi = ctypes.windll.shell32, ctypes.windll.gdi32
        large = wt.HICON()
        if shell32.ExtractIconExW(path, 0, ctypes.byref(large), None, 1) < 1 or not large:
            return None
        n = 48
        # 64-bit handles: say so, or ctypes cuts them to 32 bits
        user32.GetDC.restype = wt.HDC
        gdi.CreateCompatibleDC.restype = wt.HDC
        gdi.CreateCompatibleDC.argtypes = [wt.HDC]
        gdi.SelectObject.restype = wt.HGDIOBJ
        gdi.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        user32.DrawIconEx.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.HICON, ctypes.c_int, ctypes.c_int,
                                      wt.UINT, wt.HBRUSH, wt.UINT]
        gdi.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                         wt.HANDLE, wt.DWORD]
        gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
        gdi.DeleteDC.argtypes = [wt.HDC]
        user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        user32.DestroyIcon.argtypes = [wt.HICON]
        hdc = user32.GetDC(None)
        mem = gdi.CreateCompatibleDC(hdc)

        class BMI(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

        bmi = BMI(ctypes.sizeof(BMI), n, -n, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        gdi.CreateDIBSection.restype = wt.HBITMAP
        dib = gdi.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old = gdi.SelectObject(mem, dib)
        user32.DrawIconEx(mem, 0, 0, large, n, n, 0, None, 3)   # DI_NORMAL
        raw = ctypes.string_at(bits, n * n * 4)
        gdi.SelectObject(mem, old)
        img = Image.frombuffer("RGBA", (n, n), raw, "raw", "BGRA", 0, 1)
        if not any(img.getchannel("A").getdata()):   # an old icon with no alpha: treat it as opaque
            img.putalpha(255)
        gdi.DeleteObject(dib)
        gdi.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
        user32.DestroyIcon(large)
        os.makedirs(folder, exist_ok=True)
        img.save(out)
        return out
    except Exception:
        return None


def app_logo(name, size, exe=None):
    """A small square picture for an app: its official logo from logos/<name>.png, or for an
    app you added yourself the icon of its own program, otherwise a rounded badge in the
    app's color with its first letter."""
    key = (name, size, exe)
    if key in _LOGOS:
        return _LOGOS[key]
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    slug = "".join(ch for ch in name.lower() if ch.isalnum())
    path = os.path.join(base, "logos", slug + ".png")
    if exe and not os.path.exists(path):
        path = exe_icon_png(exe) or path
    big = size * 4
    if os.path.exists(path):
        img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
    else:
        color = BRAND.get(name, ACCENT)
        img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, big - 1, big - 1), radius=big // 4, fill=color)
        letter = (name.strip()[:1] or "?").upper()
        try:
            font = ImageFont.truetype("segoeuib.ttf", int(big * 0.58))
        except Exception:
            font = ImageFont.load_default()
        fg = "#1a1a1a" if name == "Snapchat" else "white"
        d.text((big / 2, big / 2), letter, fill=fg, font=font, anchor="mm")
        img = img.resize((size, size), Image.LANCZOS)
    _LOGOS[key] = ImageTk.PhotoImage(img)
    return _LOGOS[key]


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def make_toggle(parent, tkmod, get_state, on_click, w=34, h=18, label="", bg=None):
    # takefocus + a visible ring + Space/Enter make this reachable without a mouse.
    bg = bg or CARD
    c = tkmod.Canvas(parent, width=w + 4, height=h + 4, bg=bg, highlightthickness=2,
                     highlightbackground=bg, highlightcolor=ACCENT, cursor="hand2", takefocus=1)

    def redraw():
        c.delete("all")
        on = get_state()
        color = ACCENT if on else OFF
        # a pill (two circles and a box) with a white knob inside it, 2 px from its edge
        x1, y1, x2, y2 = 3, 3, w + 1, h + 1
        d = y2 - y1
        c.create_oval(x1, y1, x1 + d, y2, fill=color, outline=color)
        c.create_oval(x2 - d, y1, x2, y2, fill=color, outline=color)
        c.create_rectangle(x1 + d / 2, y1, x2 - d / 2, y2, fill=color, outline=color)
        k = d - 4
        kx = x2 - 2 - k if on else x1 + 2
        c.create_oval(kx, y1 + 2, kx + k, y1 + 2 + k, fill="white", outline="white")

    def clicked(_):
        on_click()
        redraw()

    c.bind("<Button-1>", clicked)
    c.bind("<space>", clicked)
    c.bind("<Return>", clicked)
    redraw()
    return c, redraw


WINDOW_W = 760
SCREEN_HEIGHT_OVERRIDE = None   # tests only: pretend the screen's work area is this tall


def windows(n):
    return f"{n} window" if n == 1 else f"{n} windows"


def max_window_height():
    """Tallest the settings window may be: the work area of the screen it opens on, minus room
    for the title bar and a little margin."""
    if SCREEN_HEIGHT_OVERRIDE:
        return SCREEN_HEIGHT_OVERRIDE - 60
    return monitor_work_rect_at_cursor()[3] - 60


def run_ui(root, shield, background):
    import tkinter as tk
    import tkinter.font as tkfont
    global WINDOW_W

    # Text grows with Windows' display scaling (125%, 150%...) but pixel sizes don't: scale the
    # window and the pictures the same way the text scales.
    sc = max(1.0, root.winfo_fpixels("1i") / 96)
    WINDOW_W = int(800 * sc)
    height = min(int(580 * sc), max_window_height())
    root.title(APP_NAME)
    root.geometry(f"{WINDOW_W}x{height}")
    root.minsize(int(640 * sc), min(int(420 * sc), height))
    shield.skip.add(root.winfo_id())
    try:
        from PIL import ImageTk
        from icon import make_image
        root._win_icon = ImageTk.PhotoImage(make_image(64))
        root.iconphoto(True, root._win_icon)
    except Exception:
        pass
    families = set(tkfont.families(root))
    icon_font = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), None)

    def hide_to_tray():
        root.withdraw()
        return True

    root.protocol("WM_DELETE_WINDOW", hide_to_tray)
    if background:
        root.withdraw()

    ui = {"page": "Dashboard", "after": None}

    def build():
        apply_theme(shield.cfg.get("theme", "light"))
        _LOGOS.clear()
        for w in root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        root.configure(bg=BG)
        _build(tk, root, shield, ui, sc, icon_font, rebuild)

    def rebuild():
        if ui["after"]:
            root.after_cancel(ui["after"])
            ui["after"] = None
        build()

    build()
    return root


def _build(tk, root, shield, ui, sc, icon_font, rebuild):
    px = lambda n: int(n * sc)
    redraws = []

    outer = tk.Frame(root, bg=BG)
    outer.pack(fill="both", expand=True)

    # ---- sidebar
    side = tk.Frame(outer, bg=SIDE, width=px(178))
    side.pack(side="left", fill="y")
    side.pack_propagate(False)
    tk.Frame(outer, bg=LINE, width=1).pack(side="left", fill="y")

    brand = tk.Frame(side, bg=SIDE)
    brand.pack(fill="x", padx=px(14), pady=(px(16), px(18)))
    try:
        from PIL import Image, ImageTk
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        img = Image.open(os.path.join(base, "hx_logo.png")).convert("RGBA")
        h = px(30)   # keep the logo's own shape (it is wider than tall), never squeeze it square
        img = img.resize((round(img.width * h / img.height), h), Image.LANCZOS)
        root._hx_logo = ImageTk.PhotoImage(img)
        tk.Label(brand, image=root._hx_logo, bg=SIDE).pack(side="left", padx=(0, px(8)))
    except Exception:
        pass
    names = tk.Frame(brand, bg=SIDE)
    names.pack(side="left")
    tk.Label(names, text="Share Shield", bg=SIDE, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w")
    tk.Label(names, text="by Husnexa", bg=SIDE, fg=MUTED2, font=("Segoe UI", 8)).pack(anchor="w")

    NAV = (("Dashboard", "\uE80F"), ("Apps to hide", "\uE71D"), ("Websites", "\uE774"),
           ("Hotkeys", "\uE765"), ("Settings", "\uE713"))
    nav_rows = {}

    def paint_nav(hover=None):
        for name, (row, parts) in nav_rows.items():
            if name == ui["page"]:
                bg, fg = ACCENT_SOFT, ACCENT_TEXT
            else:
                bg, fg = (HOVER if name == hover else SIDE), MUTED
            for w in (row,) + parts:
                w.config(bg=bg)
            for w in parts:
                w.config(fg=fg)

    for name, glyph in NAV:
        row = tk.Frame(side, bg=SIDE, cursor="hand2", takefocus=1)
        row.pack(fill="x", padx=px(10), pady=1)
        parts = []
        if icon_font:
            parts.append(tk.Label(row, text=glyph, bg=SIDE, font=(icon_font, 11), width=2))
            parts[-1].pack(side="left", padx=(px(8), 0), pady=px(8))
        parts.append(tk.Label(row, text=name, bg=SIDE, font=("Segoe UI", 10), anchor="w"))
        parts[-1].pack(side="left", padx=px(8), pady=px(8))
        nav_rows[name] = (row, tuple(parts))
        for w in (row, *parts):
            w.bind("<Button-1>", lambda e, n=name: show(n))
            w.bind("<Enter>", lambda e, n=name: paint_nav(hover=n))
            w.bind("<Leave>", lambda e: paint_nav())
        row.bind("<Return>", lambda e, n=name: show(n))

    side_foot = tk.Frame(side, bg=SIDE)
    side_foot.pack(side="bottom", fill="x", padx=px(18), pady=px(14))
    upd_side = tk.Label(side_foot, text="", bg=SIDE, fg=MUTED, font=("Segoe UI", 8), anchor="w", cursor="hand2")
    upd_side.pack(fill="x")
    upd_side.bind("<Button-1>", lambda e: shield.start_update() if shield.update_info else shield.check_update_now())
    tk.Label(side_foot, text=f"Version {VERSION}", bg=SIDE, fg=MUTED2, font=("Segoe UI", 8), anchor="w").pack(fill="x")
    tk.Label(side_foot, text=f"By {MAKER}", bg=SIDE, fg=MUTED2, font=("Segoe UI", 8), anchor="w").pack(fill="x")

    # ---- content: one scrollable page
    right = tk.Frame(outer, bg=BG)
    right.pack(side="left", fill="both", expand=True)
    canvas = tk.Canvas(right, bg=BG, highlightthickness=0, bd=0)
    canvas.pack(side="left", fill="both", expand=True)
    from tkinter import ttk
    style = ttk.Style(root)
    style.theme_use("clam")   # the only built-in theme whose scrollbar colours can be changed
    style.configure("Shield.Vertical.TScrollbar", background=OFF, troughcolor=BG, bordercolor=BG,
                    lightcolor=OFF, darkcolor=OFF, arrowcolor=MUTED, gripcount=0)
    vbar = ttk.Scrollbar(right, orient="vertical", command=canvas.yview, style="Shield.Vertical.TScrollbar")
    canvas.configure(yscrollcommand=vbar.set)
    page = tk.Frame(canvas, bg=BG)
    page_id = canvas.create_window(0, 0, window=page, anchor="nw")

    def update_scroll(_=None):
        root.update_idletasks()
        canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), page.winfo_reqheight()))
        if page.winfo_reqheight() > canvas.winfo_height() + 2:
            if not vbar.winfo_ismapped():
                vbar.pack(side="right", fill="y", before=canvas)
        elif vbar.winfo_ismapped():
            vbar.pack_forget()
            canvas.yview_moveto(0)

    canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(page_id, width=e.width), update_scroll()))
    page.bind("<Configure>", lambda e: canvas.configure(scrollregion=(0, 0, canvas.winfo_width(),
                                                                       page.winfo_reqheight())))

    def on_wheel(e):
        if vbar.winfo_ismapped():
            canvas.yview_scroll(int(-e.delta / 120), "units")

    root.bind_all("<MouseWheel>", on_wheel)
    PAD = px(24)

    # update bar, shown on every page while an update is waiting
    top = tk.Frame(page, bg=BG)
    top.pack(fill="x")
    update_bar = tk.Frame(top, bg=ACCENT, cursor="hand2")
    update_text = tk.Label(update_bar, text="", bg=ACCENT, fg="white", font=("Segoe UI", 10, "bold"),
                           anchor="w", cursor="hand2")
    update_text.pack(side="left", padx=px(14), pady=px(10))
    update_btn = tk.Label(update_bar, text="Download", bg="white", fg=ACCENT, font=("Segoe UI", 9, "bold"),
                          padx=px(12), pady=px(3), cursor="hand2", takefocus=1)
    update_btn.pack(side="right", padx=px(12))
    for w in (update_bar, update_text, update_btn):
        w.bind("<Button-1>", lambda e: shield.start_update())
    update_btn.bind("<Return>", lambda e: shield.start_update())

    pages = {}

    def new_page(name, subtitle):
        f = tk.Frame(page, bg=BG)
        tk.Label(f, text=name, bg=BG, fg=TEXT, font=("Segoe UI", 17, "bold"), anchor="w").pack(
            fill="x", padx=PAD, pady=(px(20), 0))
        tk.Label(f, text=subtitle, bg=BG, fg=MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
                 wraplength=WINDOW_W - px(240)).pack(fill="x", padx=PAD, pady=(px(2), px(14)))
        pages[name] = f
        return f

    def card(parent, pady=(0, 10), bg=None, line=None):
        f = tk.Frame(parent, bg=bg or CARD, highlightthickness=1, highlightbackground=line or LINE)
        f.pack(fill="x", padx=PAD, pady=(px(pady[0]), px(pady[1])))
        return f

    def button(parent, text, command, primary=False):
        bg, fg = (ACCENT, "white") if primary else (FIELD, TEXT)
        hover = ACCENT_HOVER if primary else HOVER
        if not primary:
            bg = CARD
        b = tk.Label(parent, text=text, bg=bg, fg=fg, font=("Segoe UI", 9, "bold" if primary else "normal"),
                     padx=px(14), pady=px(6), cursor="hand2", takefocus=1,
                     highlightthickness=0 if primary else 1, highlightbackground=LINE)
        b.bind("<Button-1>", lambda e: command())
        b.bind("<Return>", lambda e: command())
        b.bind("<space>", lambda e: command())
        b.bind("<Enter>", lambda e: b.config(bg=hover))
        b.bind("<Leave>", lambda e: b.config(bg=bg))
        return b

    def toggle_row(parent, label, get_state, on_click, note=None):
        row = card(parent, pady=(0, 8))
        sw, redraw = make_toggle(row, tk, get_state, on_click)
        sw.pack(side="right", padx=px(14), pady=px(10))
        text = tk.Frame(row, bg=CARD)
        text.pack(side="left", fill="x", expand=True, padx=(px(14), 0), pady=px(10))
        tk.Label(text, text=label, bg=CARD, fg=TEXT, font=("Segoe UI", 10), anchor="w").pack(fill="x")
        if note:
            tk.Label(text, text=note, bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w", justify="left",
                     wraplength=WINDOW_W - px(330)).pack(fill="x", pady=(2, 0))
        redraws.append(redraw)
        return redraw

    def section(parent, text):
        tk.Label(parent, text=text, bg=BG, fg=MUTED, font=("Segoe UI", 9, "bold"), anchor="w").pack(
            fill="x", padx=PAD, pady=(px(10), px(6)))

    def toggle_capture_exclude():
        shield.cfg["capture_exclude"] = not shield.cfg.get("capture_exclude", False)
        save_settings(shield.cfg)

    # ================= Dashboard
    dash = new_page("Dashboard", "Hide private apps from screen share and remote viewers.")
    hero = card(dash, pady=(0, 12), bg=HERO, line=HERO_LINE)
    ring = tk.Canvas(hero, width=px(64), height=px(64), bg=HERO, highlightthickness=0)
    ring.pack(side="left", padx=px(18), pady=px(18))
    hero_text = tk.Frame(hero, bg=HERO)
    hero_text.pack(side="left", fill="x", expand=True, pady=px(16))
    status_title = tk.Label(hero_text, text="", font=("Segoe UI", 15, "bold"), bg=HERO, fg=TEXT, anchor="w")
    status_title.pack(fill="x")
    status_detail = tk.Label(hero_text, text="", font=("Segoe UI", 9), bg=HERO, fg=MUTED, anchor="w",
                             justify="left", wraplength=WINDOW_W - px(420))
    status_detail.pack(fill="x", pady=(px(2), px(10)))

    def main_action():
        if not shield.cfg["enabled"]:
            shield.toggle_enabled()
        else:
            shield.toggle_sharing_mode()

    main_btn = button(hero_text, "", main_action, primary=True)
    main_btn.pack(anchor="w")

    stats = tk.Frame(dash, bg=BG)
    stats.pack(fill="x", padx=PAD, pady=(0, px(12)))
    stat_vals = []
    for i, label in enumerate(("Hidden now", "Apps on your list", "This app uses")):
        stats.grid_columnconfigure(i, weight=1, uniform="s")
        c = tk.Frame(stats, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else px(5), 0 if i == 2 else px(5)))
        tk.Label(c, text=label, bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w").pack(
            fill="x", padx=px(12), pady=(px(10), 0))
        v = tk.Label(c, text="-", bg=CARD, fg=TEXT, font=("Segoe UI", 15, "bold"), anchor="w")
        v.pack(fill="x", padx=px(12), pady=(0, px(10)))
        stat_vals.append(v)

    acts = tk.Frame(dash, bg=BG)
    acts.pack(fill="x", padx=PAD, pady=(0, px(12)))
    acts.grid_columnconfigure(0, weight=1, uniform="a")
    acts.grid_columnconfigure(1, weight=1, uniform="a")
    peek_btn = button(acts, "Hold to peek  (F8)", lambda: None)
    peek_btn.grid(row=0, column=0, sticky="ew", padx=(0, px(5)))
    peek_btn.unbind("<Button-1>")
    peek_btn.bind("<ButtonPress-1>", lambda e: shield._set_peek(True))
    peek_btn.bind("<ButtonRelease-1>", lambda e: shield._set_peek(False))
    reveal_btn = button(acts, "Show one area  (F10)", shield.toggle_reveal_select)
    reveal_btn.grid(row=0, column=1, sticky="ew", padx=(px(5), 0))

    toggle_row(dash, "Live copy: clear for me, hidden from viewers",
               lambda: shield.cfg.get("capture_exclude", False), toggle_capture_exclude,
               note="You keep using WhatsApp normally while Zoom, Meet, Teams and AnyDesk see a "
                    "\"Private\" panel. Needs Windows 10 (2004) or newer.")

    # ================= Apps to hide
    apps = new_page("Apps to hide", "A ticked app is hidden both as the app and as a browser tab.")
    grid = tk.Frame(apps, bg=BG)
    grid.pack(fill="x", padx=PAD)
    for col in range(3):
        grid.grid_columnconfigure(col, weight=1, uniform="t")

    def extras():
        """The user's own apps and websites: (raw entry, shown name, kind)."""
        out = [(p, p[:-4] if p.lower().endswith(".exe") else p, "app") for p in shield.cfg["private_processes"]]
        return out + [(k, k, "site") for k in shield.cfg["private_title_keywords"]]

    def remove_extra(raw, kind):
        key = "private_processes" if kind == "app" else "private_title_keywords"
        shield.cfg[key] = [x for x in shield.cfg[key] if x != raw]
        shield.cfg["off"] = [o for o in shield.cfg.get("off", []) if o.lower() != raw.lower()]
        save_settings(shield.cfg)
        render_ticks()
        if kind == "site":
            b_titles.delete("1.0", "end")
            b_titles.insert("1.0", "\n".join(shield.cfg["private_title_keywords"]))

    def render_ticks():
        for w in grid.winfo_children():
            w.destroy()
        ticked = set(shield.cfg.get("presets", []))
        off = {o.lower() for o in shield.cfg.get("off", [])}
        items = [(name, name, name in ticked, None) for name, _, _ in PRESETS]
        items += [(raw, shown, raw.lower() not in off, kind) for raw, shown, kind in extras()]
        for i, (key, shown, on, kind) in enumerate(items):
            state = {"on": on}

            def flip(key=key, state=state, kind=kind):
                state["on"] = not state["on"]
                if kind is None:
                    names = [n for n in shield.cfg.get("presets", []) if n != key]
                    shield.cfg["presets"] = [n for n, _, _ in PRESETS if n in names or (n == key and state["on"])]
                else:
                    rest = [o for o in shield.cfg.get("off", []) if o.lower() != key.lower()]
                    shield.cfg["off"] = rest if state["on"] else rest + [key]
                save_settings(shield.cfg)

            tile = tk.Frame(grid, bg=CARD, highlightthickness=1, highlightbackground=LINE)
            tile.grid(row=i // 3, column=i % 3, sticky="ew", padx=px(3), pady=px(3))
            tk.Label(tile, image=app_logo(shown, px(18), exe=key if kind == "app" else None), bg=CARD).pack(side="left", padx=(px(8), px(6)), pady=px(7))
            sw, _ = make_toggle(tile, tk, lambda s=state: s["on"], flip, w=px(26), h=px(14))
            sw.pack(side="right", padx=(0, px(4)))
            if kind:
                x = tk.Label(tile, text="✕", bg=CARD, fg=MUTED2, font=("Segoe UI", 8), cursor="hand2")
                x.pack(side="right", padx=(0, px(2)))
                x.bind("<Button-1>", lambda e, r=key, k=kind: remove_extra(r, k))
            tk.Label(tile, text=shown, bg=CARD, fg=TEXT, font=("Segoe UI", 9), anchor="w").pack(
                side="left", fill="x", expand=True)
        update_scroll()

    add_row = tk.Frame(apps, bg=BG)
    add_row.pack(fill="x", padx=PAD, pady=(px(12), 0))
    saved = tk.Label(add_row, text="", bg=BG, fg=GREEN, font=("Segoe UI", 8))

    def flash_saved():
        saved.config(text="Saved")
        root.after(1200, lambda: saved.config(text=""))

    def set_apps(names):
        shield.cfg["private_processes"] = names
        save_settings(shield.cfg)
        render_ticks()
        flash_saved()

    def pick_app():
        have = {p.lower() for p in shield.cfg["private_processes"]}
        # never offer this app itself or parts of Windows (hiding Explorer would cover the desktop)
        have |= {os.path.basename(sys.executable).lower(), "explorer.exe", "textinputhost.exe",
                 "applicationframehost.exe", "shellexperiencehost.exe", "systemsettings.exe",
                 "searchhost.exe", "startmenuexperiencehost.exe"}
        found = {}
        for _h, title, exe, _min in list_windows(shield.skip):
            if exe and exe.lower() not in have and exe.lower() not in found:
                found[exe.lower()] = (exe, title)
        top = tk.Toplevel(root, bg=BG)
        top.title("Add an app")
        top.transient(root)
        top.resizable(False, False)
        tk.Label(top, text="Pick an open app to always hide:", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=14, pady=(12, 6))
        lb = tk.Listbox(top, bg=CARD, fg=TEXT, selectbackground=ACCENT, relief="flat", height=10, width=48,
                        font=("Segoe UI", 9), activestyle="none", highlightthickness=1,
                        highlightbackground=LINE)
        items = sorted(found.values(), key=lambda v: v[0].lower())
        for exe, title in items:
            lb.insert("end", f"{exe}   -   {title[:40]}")
        lb.pack(padx=14)
        tk.Label(top, text="Or type a program name (for example Slack.exe):", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(10, 2))
        entry = tk.Entry(top, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 9),
                         highlightthickness=1, highlightbackground=LINE)
        entry.pack(fill="x", padx=14, ipady=3)

        def add(_=None):
            name = entry.get().strip()
            if not name and lb.curselection():
                name = items[lb.curselection()[0]][0]
            if name and name.lower() not in have:
                set_apps(shield.cfg["private_processes"] + [name])
            top.destroy()

        lb.bind("<Double-Button-1>", add)
        entry.bind("<Return>", add)
        row = tk.Frame(top, bg=BG)
        row.pack(fill="x", padx=14, pady=12)
        button(row, "Add", add, primary=True).pack(side="right")
        button(row, "Cancel", top.destroy).pack(side="right", padx=8)
        root._add_app_window = top

    button(add_row, "+  Add an app", pick_app, primary=True).pack(side="left")
    button(add_row, "+  Add a website", lambda: show("Websites")).pack(side="left", padx=px(8))
    saved.pack(side="left", padx=px(8))

    # ================= Websites
    sites = new_page("Websites", "Hide any website by a word from its browser tab's title - one per line. "
                                 "Example: Upwork. Facebook, Instagram, Gmail and the others are already "
                                 "in Apps to hide.")
    sc_card = card(sites)
    b_titles = tk.Text(sc_card, height=8, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                       font=("Consolas", 10), bd=0, padx=px(8), pady=px(6))
    b_titles.pack(fill="x", padx=px(12), pady=px(12))
    b_titles.insert("1.0", "\n".join(shield.cfg["private_title_keywords"]))
    SITE_NOTE = "Saved on its own while you type. Each word also shows in Apps to hide."
    site_saved = tk.Label(sites, text=SITE_NOTE, bg=BG, fg=MUTED2, font=("Segoe UI", 8), anchor="w")
    site_saved.pack(fill="x", padx=PAD)
    pending = [None]

    def save_keywords(_=None):
        pending[0] = None
        words = [l.strip() for l in b_titles.get("1.0", "end").splitlines() if l.strip()]
        if words != shield.cfg["private_title_keywords"]:
            shield.cfg["private_title_keywords"] = words
            save_settings(shield.cfg)
            site_saved.config(text="Saved", fg=GREEN)
            root.after(1200, lambda: site_saved.winfo_exists() and site_saved.config(text=SITE_NOTE, fg=MUTED2))
            render_ticks()

    def keywords_changed(_=None):
        if pending[0]:
            root.after_cancel(pending[0])
        pending[0] = root.after(700, save_keywords)

    b_titles.bind("<KeyRelease>", keywords_changed)
    b_titles.bind("<FocusOut>", save_keywords)
    render_ticks()

    # ================= Hotkeys
    keys = new_page("Hotkeys", "They work with Zoom, Meet, AnyDesk and any other tool. Only your own keyboard "
                               "can use them - a remote viewer's keys are ignored.")
    for key, title, what in (("F9", "Sharing Mode on / off", "Hides your private windows before you share."),
                             ("F8", "Hold to peek", "Shows everything while you hold the key."),
                             ("F10", "Show one area", "Pick a part of a hidden window to show, press again to "
                                                      "cover it.")):
        r = card(keys, pady=(0, 8))
        tk.Label(r, text=key, bg=FIELD, fg=ACCENT_TEXT, font=("Consolas", 11, "bold"), width=4,
                 pady=px(6)).pack(side="left", padx=px(14), pady=px(12))
        t = tk.Frame(r, bg=CARD)
        t.pack(side="left", fill="x", expand=True)
        tk.Label(t, text=title, bg=CARD, fg=TEXT, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(t, text=what, bg=CARD, fg=MUTED, font=("Segoe UI", 9), anchor="w").pack(fill="x")

    # ================= Settings
    sets = new_page("Settings", "How the app looks and starts.")
    section(sets, "Appearance")
    look = card(sets)
    tk.Label(look, text="Theme", bg=CARD, fg=TEXT, font=("Segoe UI", 10)).pack(side="left", padx=px(14), pady=px(12))
    seg = tk.Frame(look, bg=FIELD)
    seg.pack(side="right", padx=px(14))
    for name in ("light", "dark"):
        on = shield.cfg.get("theme", "light") == name

        def pick(name=name):
            if shield.cfg.get("theme", "light") != name:
                shield.cfg["theme"] = name
                save_settings(shield.cfg)
                root.after(10, rebuild)

        b = tk.Label(seg, text=name.title(), bg=ACCENT if on else FIELD, fg="white" if on else MUTED,
                     font=("Segoe UI", 9, "bold" if on else "normal"), padx=px(16), pady=px(4), cursor="hand2")
        b.pack(side="left", padx=px(2), pady=px(2))
        b.bind("<Button-1>", lambda e, p=pick: p())

    section(sets, "General")
    toggle_row(sets, "Start with Windows", startup_enabled, lambda: set_startup(not startup_enabled()))
    toggle_row(sets, "Shield switched on", lambda: shield.cfg["enabled"], shield.toggle_enabled,
               note="Keep this on. When it is off nothing is hidden and F9 only warns you.")
    section(sets, "Updates")
    up = card(sets)
    tk.Label(up, text=f"Version {VERSION}", bg=CARD, fg=TEXT, font=("Segoe UI", 10)).pack(
        side="left", padx=px(14), pady=px(12))
    button(up, "Check for updates", shield.check_update_now).pack(side="right", padx=px(14))
    tk.Label(sets, text="Closing this window keeps the app running in the system tray.",
             bg=BG, fg=MUTED2, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=PAD, pady=(px(8), px(20)))

    def show(name):
        ui["page"] = name
        for n, f in pages.items():
            if n != name:
                f.pack_forget()
        pages[name].pack(fill="x", pady=(0, px(16)))
        paint_nav()
        canvas.yview_moveto(0)
        update_scroll()

    root._show_page = show

    cpu = {"proc": None, "next": 0.0, "text": "-"}

    def usage():
        if time.time() < cpu["next"]:
            return cpu["text"]
        cpu["next"] = time.time() + 2
        try:
            import psutil
            if cpu["proc"] is None:
                cpu["proc"] = psutil.Process()
                cpu["proc"].cpu_percent(None)
            pct = cpu["proc"].cpu_percent(None) / (psutil.cpu_count() or 1)
            mb = cpu["proc"].memory_info().rss / 1048576
            cpu["text"] = f"{pct:.1f}%  ·  {mb:.0f} MB"
        except Exception:
            cpu["text"] = "-"
        return cpu["text"]

    def refresh():
        for fn in redraws:
            fn()
        reveal_btn.config(text="Cover the area again  (F10)" if shield.reveal_rect is not None
                          else "Show one area  (F10)")
        peek_btn.config(fg=AMBER if shield.paused else TEXT)
        sharing = shield.cfg.get("sharing_mode", False)
        if not shield.hook_ok:
            color, title, detail = RED, "Hotkeys unavailable", "F8/F9/F10 won't respond - restart the app"
        elif not shield.cfg["enabled"]:
            color, title, detail = RED, "Shield switched off", "Nothing is hidden - switch it on in Settings"
        elif not sharing:
            color, title, detail = MUTED2, "Sharing Mode is off", "Press F9 or the button before you share"
        elif shield.paused:
            color, title, detail = AMBER, "Peeking", "Visible to you and anyone sharing"
        elif shield.problem:
            color, title, detail = RED, "NOT fully protected", ("A private app could not be hidden - stop sharing "
                                                                "or close it, then restart Share Shield")
        elif shield.reveal_rect is not None:
            color, title, detail = AMBER, "Showing a selected area", "Press F10 again to cover it"
        elif shield.cfg.get("capture_exclude", False) and shield.covers and shield.covers.supported is False:
            color, title, detail = ACCENT, "You're protected", (f"Hiding {windows(shield.covered)} - live copy "
                                                                "needs a newer Windows")
        elif shield.cfg.get("capture_exclude", False) and shield.live_showing:
            color, title, detail = ACCENT, "You're protected", (f"{windows(shield.live_showing)} clear for you, "
                                                                "hidden from viewers")
        elif shield.covered:
            color, title, detail = ACCENT, "You're protected", f"Hiding {windows(shield.covered)} from viewers"
        else:
            color, title, detail = ACCENT, "You're protected", "Nothing private is open right now"
        ring.delete("all")
        r = px(64)
        ring.create_oval(px(4), px(4), r - px(4), r - px(4), outline=color, width=px(3))
        if color == ACCENT:
            ring.create_line(px(21), px(33), px(29), px(41), px(44), px(23), fill=color, width=px(3),
                             capstyle="round", joinstyle="round")
        elif color == AMBER:
            ring.create_line(px(32), px(18), px(32), px(36), fill=color, width=px(3), capstyle="round")
            ring.create_oval(px(30), px(41), px(34), px(45), fill=color, outline="")
        else:
            ring.create_line(px(22), px(22), px(42), px(42), fill=color, width=px(3), capstyle="round")
            ring.create_line(px(42), px(22), px(22), px(42), fill=color, width=px(3), capstyle="round")
        status_title.config(text=title)
        status_detail.config(text=detail)
        main_btn.config(text="Switch the shield on" if not shield.cfg["enabled"]
                        else ("Turn off  ·  F9" if sharing else "Turn on  ·  F9"))
        stat_vals[0].config(text=str(shield.covered if sharing and shield.cfg["enabled"] else 0))
        off = {o.lower() for o in shield.cfg.get("off", [])}
        stat_vals[1].config(text=str(len(shield.cfg.get("presets", [])) +
                                     sum(1 for raw, _, _ in extras() if raw.lower() not in off)))
        stat_vals[2].config(text=usage())

        was_mapped = update_bar.winfo_ismapped()
        if shield.update_info:
            tag = shield.update_info[0]
            state = shield.update_state
            waiting = bool(state and state[0] == "ready" and not shield.can_install_update())
            if state and state[0] == "ready" and not waiting:
                shield.finish_update()
                state = shield.update_state
            if state and state[0] == "downloading":
                text, btn = f"Downloading {tag}...  {int(state[1] * 100)}%", None
            elif waiting:
                text, btn = f"{tag} is downloaded - it installs when you turn Sharing Mode off", None
            elif state and state[0] in ("ready", "installing"):
                text, btn = f"Installing {tag} - the app will restart", None
            elif state and state[0] == "failed":
                text, btn = "Update didn't download", "Open page"
            else:
                text, btn = f"New version {tag} is ready", "Update now" if (
                    shield.update_info[2] and updater.can_self_update()) else "Download"
            update_text.config(text=text)
            if btn:
                update_btn.config(text=btn)
                if not update_btn.winfo_ismapped():
                    update_btn.pack(side="right", padx=px(12))
            else:
                update_btn.pack_forget()
            if not was_mapped:
                update_bar.pack(fill="x", padx=PAD, pady=(px(16), 0))
                update_scroll()
            upd_side.config(text=f"Update {tag} ready", fg=ACCENT_TEXT)
            if not shield._update_toasted:
                shield._update_toasted = True
                shield.show_toast(f"Update available: {tag}", ACCENT)
        else:
            if was_mapped:
                update_bar.pack_forget()
            upd_side.config(text="Check for updates", fg=MUTED)
        ui["after"] = root.after(300, refresh)

    show(ui["page"])
    refresh()


def start_tray(shield, root):
    try:
        import pystray
        from icon import make_image
    except Exception:
        return None

    # These callbacks run on pystray's own thread. Tk is not thread-safe, so anything that
    # touches a window (the toast, the F10 selection overlay, showing or closing the settings
    # window, the update) is queued and done by tick_loop on the Tk main thread, like the hotkeys.
    def show(*_):
        shield._pending.put("show")

    def quit_app(*_):
        try:
            tray.stop()
        except Exception:
            pass
        shield._pending.put("quit")

    menu = pystray.Menu(
        pystray.MenuItem("Open settings", show, default=True),
        pystray.MenuItem("Sharing Mode  (F9)", lambda *_: shield._pending.put("sharing"),
                         checked=lambda item: shield.cfg.get("sharing_mode", False)),
        pystray.MenuItem("Peek  (hold F8)", lambda *_: shield._pending.put("peek_toggle"),
                         checked=lambda item: shield.paused),
        pystray.MenuItem("Selective Reveal  (F10)", lambda *_: shield._pending.put("reveal"),
                         checked=lambda item: shield.reveal_rect is not None),
        pystray.MenuItem("Shield switched on", lambda *_: shield._pending.put("toggle_enabled"),
                         checked=lambda item: shield.cfg["enabled"]),
        pystray.MenuItem("Start with Windows", lambda *_: set_startup(not startup_enabled()),
                         checked=lambda item: startup_enabled()),
        pystray.MenuItem(lambda item: f"Update available: {shield.update_info[0]}"
                         if shield.update_info else "Check for Updates",
                         lambda *_: shield._pending.put("update" if shield.update_info else "check_update")),
        pystray.MenuItem("Quit", quit_app),
    )
    tray = pystray.Icon(APP_ID, make_image(64, badge=("on" if shield.protecting() else "off")),
                        f"{APP_NAME} - {shield.tray_state()}", menu)
    tray.run_detached()
    return tray


def single_instance():
    kernel32.CreateMutexW(None, False, "Local\\" + APP_ID + "_Mutex")
    first = ctypes.get_last_error() != 183
    ev = kernel32.CreateEventW(None, False, False, "Local\\" + APP_ID + "_Show")
    if not first:
        kernel32.SetEvent(ev)
        return False, ev
    return True, ev


def restore_notifications():
    """Turn on again what Sharing Mode muted and a stopped app could not undo."""
    cfg = load_settings()
    for aumid, prev in cfg.get("muted_notifications", {}).items():
        set_app_notifications(aumid, enabled=bool(prev))
    if cfg.get("muted_notifications"):
        cfg["muted_notifications"] = {}
        save_settings(cfg)


def remove_files_command(exe):
    """Deletes what the installer put there and then the folder only if it is empty: the folder
    may be one the user chose, with other things in it."""
    d = os.path.dirname(exe)
    return (f'cmd /c ping -n 3 127.0.0.1 >nul & del /q "{exe}" & '
            f'rmdir /s /q "{os.path.join(d, "_internal")}" & rmdir "{d}"')


def uninstall():
    import shutil
    import winreg
    if getattr(sys, "frozen", False):
        subprocess.run(["taskkill", "/F", "/IM", os.path.basename(sys.executable), "/FI", f"PID ne {os.getpid()}"],
                       capture_output=True, creationflags=0x08000000)
    restore_notifications()
    set_startup(False)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    # The installer puts the Desktop shortcut in the real Desktop folder, which is under
    # OneDrive when OneDrive backs it up - look there, and in the old ~\Desktop spot too.
    desktops = {os.path.join(os.path.expanduser("~"), "Desktop")}
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:  # CSIDL_DESKTOPDIRECTORY
        desktops.add(buf.value)
    for p in [os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs", APP_NAME + ".lnk")] + \
             [os.path.join(d, APP_NAME + ".lnk") for d in desktops]:
        try:
            os.remove(p)
        except OSError:
            pass
    if "--silent" not in sys.argv:
        ctypes.windll.user32.MessageBoxW(None, f"{APP_NAME} has been removed.", f"{APP_NAME} - Uninstall", 0x40)
    if getattr(sys, "frozen", False):
        # not started from inside the folder, or Windows would keep the empty folder
        subprocess.Popen(remove_files_command(sys.executable), shell=True, creationflags=0x08000000,
                         cwd=os.environ.get("SystemRoot"))


def main():
    if "--uninstall" in sys.argv:
        uninstall()
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    first, ev = single_instance()
    if not first:
        return

    import tkinter as tk
    background = "--background" in sys.argv
    root = tk.Tk()
    shield = Shield(root)
    shield.skip.add(root.winfo_id())
    shield.install_hotkeys()
    run_ui(root, shield, background)
    tray = start_tray(shield, root)
    shield.tray = tray
    shield._update_tray()
    if shield.cfg.pop("settings_problem", False):
        save_settings(shield.cfg)
        root.after(1500, lambda: shield.show_toast(
            "The settings file was damaged. Check that every app you want hidden is still switched on.", RED, 8000))

    def watch_show_event():
        while True:
            if kernel32.WaitForSingleObject(ev, 1000) == 0:
                shield._pending.put("show")   # Tk work belongs on the main thread

    threading.Thread(target=watch_show_event, daemon=True).start()

    stop = threading.Event()

    # Network calls only - never touches Tk/Tcl, so running it on its own thread is safe.
    # The UI's own 300ms refresh() loop (main thread) just reads shield.update_info.
    threading.Thread(target=update_check_loop, daemon=True,
                     args=(shield.set_update, stop)).start()
    # A minute after start, delete installers an earlier update left in TEMP (the one that just
    # installed this version has exited by then).
    threading.Thread(target=lambda: stop.wait(60) or shield.update_state
                     or updater.cleanup_downloads(), daemon=True).start()

    # tick() runs on the SAME thread as root.mainloop(), scheduled via root.after() - Tcl/Tk is
    # not thread-safe. The cover windows themselves live on mirror.Covers' own thread and never
    # touch Tk; tick() only tells it what to cover.
    def tick_loop():
        if stop.is_set():
            return
        try:
            if shield.run_pending_hotkey_actions():
                return   # "quit" destroyed the root window - mainloop is ending
            shield.announce_update()
        except Exception:
            pass
        shield.safe_tick()
        root.after(50, tick_loop)

    root.after(50, tick_loop)
    try:
        root.mainloop()
    finally:
        stop.set()
        shield.remove_hotkeys()
        shield.release_all()
        if tray:
            try:
                tray.stop()
            except Exception:
                pass
        os._exit(0)


if __name__ == "__main__":
    main()
