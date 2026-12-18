"""
Husnexa Share Shield - keeps WhatsApp (and anything else you list) blurred, all the time,
no matter which screen-sharing or remote-access tool is running (Zoom, Google Meet, AnyDesk,
RustDesk, FatimaDesk, or anything else).

Why "always blurred" instead of "auto-detect sharing and then blur": AnyDesk, RustDesk and
similar remote-access tools give NO signal to other programs that a viewer has connected -
there is no reliable way for this app (or any app) to know "someone is watching now" for
those tools. Rather than guess and risk being wrong, this app keeps your chosen apps blurred
by default at all times, and gives you one easy key (F8) to peek at them yourself whenever
you like - press it again to blur them back. That way you are protected no matter which tool
is used, and no matter whether this app can detect it.

No code is injected into WhatsApp or any other app - that would be risky and break on every
update, so this app never does it. It only draws a blurred panel on top of the real window,
following it wherever it goes.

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

DEFAULTS = {
    "enabled": True,
    "sharing_mode": False,
    "capture_exclude": False,
    "blur_strength": 150,
    "private_processes": [
        "WhatsApp.exe", "WhatsApp.Root.exe", "Telegram.exe", "Discord.exe",
        "Signal.exe", "Messenger.exe",
    ],
    "browser_processes": ["chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe"],
    "private_title_keywords": [
        "WhatsApp", "Instagram", "Facebook", "Messenger", "Telegram",
        "Discord", "Snapchat", "TikTok", "Gmail",
    ],
}

# ------------------------------------------------------------------ Win32 plumbing

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.IsWindow.argtypes = [wt.HWND]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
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


class _WinCompAttrData(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


def apply_acrylic(hwnd, strength):
    """Blur whatever is behind this window (Windows' own acrylic blur), no injection involved.

    SetWindowCompositionAttribute is undocumented and can silently no-op on some Windows builds
    (it returns a plain bool, not an exception, so a failure here used to be invisible and the
    panel would stay fully transparent - meaning the window underneath stayed visible even
    though the app reported "Protected"). SetLayeredWindowAttributes with full alpha is called
    first as a guaranteed-opaque fallback: even if the acrylic call below does nothing, the
    panel is still a solid black rectangle that actually hides what's behind it."""
    try:
        user32.SetLayeredWindowAttributes(wt.HWND(hwnd), 0, 255, LWA_ALPHA)
    except Exception:
        pass
    try:
        policy = _AccentPolicy(4, 0, (int(strength) << 24) | 0x101010, 0)  # 4 = ACRYLICBLURBEHIND
        data = _WinCompAttrData(19, ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p), ctypes.sizeof(policy))
        ok = user32.SetWindowCompositionAttribute(wt.HWND(hwnd), ctypes.byref(data))
        return bool(ok)
    except Exception:
        return False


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


def frame_rect(hwnd):
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def subtract_rect(full, hole):
    """Split `full` (x,y,w,h) into up to 4 rects that cover it minus `hole` - a picture-frame
    mask, used to leave a hand-picked area of a blurred window uncovered (Selective Reveal)."""
    if hole is None:
        return [full]
    fx, fy, fw, fh = full
    fx2, fy2 = fx + fw, fy + fh
    hx, hy, hw, hh = hole
    hx2, hy2 = hx + hw, hy + hh
    ix1, iy1 = max(fx, hx), max(fy, hy)
    ix2, iy2 = min(fx2, hx2), min(fy2, hy2)
    if ix1 >= ix2 or iy1 >= iy2:
        return [full]
    rects = []
    if iy1 > fy:
        rects.append((fx, fy, fw, iy1 - fy))
    if iy2 < fy2:
        rects.append((fx, iy2, fw, fy2 - iy2))
    if ix1 > fx:
        rects.append((fx, iy1, ix1 - fx, iy2 - iy1))
    if ix2 < fx2:
        rects.append((ix2, iy1, fx2 - ix2, iy2 - iy1))
    return rects


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


_exe_cache = {}


def _exe_name(hwnd):
    import psutil
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid = pid.value
    name = _exe_cache.get(pid)
    if name is None:
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = ""
        _exe_cache[pid] = name
        if len(_exe_cache) > 2000:
            _exe_cache.clear()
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
    return out


def is_private(cfg, title, exe):
    tl, el = title.lower(), exe.lower()
    if el in {p.lower() for p in cfg["private_processes"]}:
        return True
    if el in {p.lower() for p in cfg["browser_processes"]}:
        return any(k and k.lower() in tl for k in cfg["private_title_keywords"])
    return False


# ------------------------------------------------------------------ settings

def load_settings():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        # utf-8-sig tolerates a BOM (e.g. if the file was ever hand-edited by a tool that writes
        # one) - with plain "utf-8", json.load() raises on a BOM and this whole block is silently
        # skipped, quietly resetting every saved setting (including sharing_mode) back to defaults.
        with open(SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_settings(cfg):
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def _version_tuple(v):
    v = v.strip().lstrip("vV")
    out = []
    for part in v.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


UPDATE_RECHECK = 6 * 3600               # seconds between checks once one has succeeded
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

class Spot:
    """A small click-through Toplevel that shows a blurred panel over one target window."""

    def __init__(self, root, skip):
        import tkinter as tk
        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        self.top.configure(bg="black")   # black = fully see-through once acrylic blur is applied
        self.top.update_idletasks()
        wid = self.top.winfo_id()
        self.hwnd = user32.GetParent(wid) or wid
        skip.update({wid, self.hwnd})
        ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT |
                              WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        self._strength = None

    def show(self, x, y, w, h, strength, target_hwnd, spot_hwnds, keep_order=False):
        if self._strength != strength:
            apply_acrylic(self.hwnd, strength)
            self._strength = strength
        if keep_order:
            # Already stacked right above the target: only move/resize. Re-inserting it every
            # tick would briefly put it above the live copy and make the window flicker.
            user32.SetWindowPos(self.hwnd, None, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOZORDER)
            return
        prev = user32.GetWindow(target_hwnd, GW_HWNDPREV)
        while prev and prev in spot_hwnds:
            prev = user32.GetWindow(prev, GW_HWNDPREV)
        user32.SetWindowPos(self.hwnd, prev, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def destroy(self):
        try:
            self.top.destroy()
        except Exception:
            pass


class Shield:
    def __init__(self, root):
        self.cfg = load_settings()
        self.root = root
        self.skip = set()          # our own window handles - never touch/blur these
        self.spots = {}            # target hwnd -> [Spot, ...] (more than one when a hole is punched)
        self.paused = False        # F8 toggles this: True = show everything normally (peek)
        self.covered = 0
        self._hook = None
        self._hook_cb = None       # keep the ctypes callback alive (GC would crash the hook)
        self._keys_down = set()    # physical keys currently held - stops auto-repeat re-firing
        # Actions queued by the keyboard hook, the tray menu thread and the "show window" event
        # thread, run later on the Tk main thread. SimpleQueue so other threads can add safely.
        self._pending = queue.SimpleQueue()
        self._muted_notifications = {}  # aumid -> previous Enabled value, while sharing mode is on
        self.reveal_rect = None    # (x,y,w,h) screen rect picked with F10 - stays uncovered
        self._selecting = False    # a Selective Reveal drag-selection is currently on screen
        self.live_copy = None      # mirror.LiveCopyManager, started the first time live copy is on
        self.live_showing = 0      # private windows whose live copy is on screen right now
        self.tray = None           # assigned by main() once the tray icon exists
        self.hook_ok = False       # set by install_hotkeys() - False means F8/F9/F10 do nothing
        self.update_info = None    # (tag, url, installer) once a background check finds a newer release
        self._update_toasted = False
        # in-app update: None, ("downloading", fraction), ("ready", path), ("installing",) or ("failed",)
        self.update_state = None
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

    def toggle_sharing_mode(self):
        self.cfg["sharing_mode"] = not self.cfg.get("sharing_mode", False)
        self.paused = False
        self.reveal_rect = None
        save_settings(self.cfg)
        self._apply_notification_mute(self.cfg["sharing_mode"])
        on = self.cfg["sharing_mode"]
        self.show_toast("Sharing Mode: ON - blurring now" if on else "Sharing Mode: OFF",
                         GREEN if on else MUTED2)
        self._update_tray()

    def show_toast(self, text, color):
        """A small corner notification near the tray clock, gone on its own - so F9 always
        gives you an immediate, obvious yes/no answer about whether it actually toggled."""
        import tkinter as tk
        mx, my, mw, mh = monitor_work_rect_at_cursor()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=CARD)
        w, h = 250, 56
        win.geometry(f"{w}x{h}+{mx + mw - w - 16}+{my + mh - h - 16}")
        tk.Label(win, text=text, bg=CARD, fg=color, font=("Segoe UI", 11, "bold"),
                 wraplength=w - 20, justify="center").pack(expand=True, fill="both", padx=6, pady=6)
        win.after(1500, win.destroy)

    def _update_tray(self):
        if self.tray is None:
            return
        try:
            from icon import make_image
            on = self.cfg.get("sharing_mode", False)
            self.tray.icon = make_image(64, badge=("on" if on else "off"))
            self.tray.title = f"{APP_NAME} - {'Sharing Mode ON' if on else 'Sharing Mode off'}"
        except Exception:
            pass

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
        if self.paused:
            self.reveal_rect = None   # full peek shows everything - a partial hole is redundant

    def _set_peek(self, on):
        """F8 is hold-to-peek on the physical keyboard: visible only while actually held down."""
        self.paused = on
        if on:
            self.reveal_rect = None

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

    @staticmethod
    def _stacked_in_order(target, spots, copy):
        """True when the windows right above `target` are exactly its blur panels with the
        live copy (if it has a painted frame) on top of them - nothing to re-stack then."""
        expected = {s.hwnd for s in spots}
        copy_hwnd = None
        if copy and copy[1]:
            copy_hwnd = copy[0]
            if not user32.IsWindowVisible(copy_hwnd):
                return False   # painted but not shown yet - place() must show it
            expected.add(copy_hwnd)
        if not expected:
            return False
        above, h = [], user32.GetWindow(target, GW_HWNDPREV)
        while h and h in expected and len(above) < len(expected):
            above.append(h)
            h = user32.GetWindow(h, GW_HWNDPREV)
        return len(above) == len(expected) and (copy_hwnd is None or above[-1] == copy_hwnd)

    def set_update(self, tag, url, installer):
        """Update-check thread: a newer release was found. A new tag clears a failed attempt."""
        if self.update_info is None or self.update_info[0] != tag:
            if self.update_state == ("failed",):
                self.update_state = None
        self.update_info = (tag, url, installer)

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
        if self.live_copy:
            self.live_copy.stop()
            self.live_copy = None
        for spots in list(self.spots.values()):
            for spot in spots:
                spot.destroy()
        self.spots.clear()

    def install_hotkeys(self):
        # IMPORTANT: a low-level keyboard hook callback runs re-entrantly, nested inside
        # whatever Win32 call the Tk event loop is making on this same thread at that instant
        # (Tcl's notifier calls PeekMessage internally). Calling ANYTHING Tkinter/Tcl-related
        # from here - even root.after() itself, which still touches Tcl's C API immediately -
        # risks corrupting Tcl's state and crashing the app on a real physical keypress. So
        # this callback only ever touches plain Python objects (a list, a set) - never Tk.
        # The actual toggling happens later, safely, from tick_loop() draining self._pending.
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
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_cb, None, 0)
        self.hook_ok = bool(self._hook)

    def remove_hotkeys(self):
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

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
                elif action == "show":
                    self.root.deiconify()
                    self.root.lift()
                elif action == "update":
                    self.start_update()
                elif action == "quit":
                    self.root.destroy()
                    return True
            except Exception:
                pass

    def tick(self):
        if self.closing:
            return
        active = self.cfg["enabled"] and self.cfg.get("sharing_mode", False) and not self.paused

        if not active:
            # Nothing to protect right now - skip the EnumWindows pass entirely rather than
            # running it every 50ms for no reason, which matters since this runs all day.
            for hwnd in list(self.spots):
                for spot in self.spots.pop(hwnd):
                    spot.destroy()
            if self.live_copy:
                self.live_copy.set_targets(())
            self.covered = 0
            self.live_showing = 0
            return

        wins = list_windows(self.skip)

        live = {h for h, *_ in wins}
        for hwnd in list(self.spots):
            if hwnd not in live:
                for spot in self.spots.pop(hwnd):
                    spot.destroy()

        targets = [(h, t, e) for h, t, e, minimized in wins
                  if not minimized and is_private(self.cfg, t, e)]
        # Live copy ("visible to me, blurred for viewers"): every private window is blurred as
        # usual - that blur is what screen sharing sees. On top of the blur sits a live copy of
        # the window that Windows hides from capture, so only the person at the PC sees it.
        # See mirror.py. Windows won't hide WhatsApp's own window, which is why a copy is used.
        live = self.cfg.get("capture_exclude", False)
        if live and self.live_copy is None:
            from mirror import LiveCopyManager
            self.live_copy = LiveCopyManager()
        copy_hwnds = self.live_copy.copy_hwnds() if self.live_copy else set()
        self.skip |= copy_hwnds

        spot_hwnds = {s.hwnd for spots in self.spots.values() for s in spots} | copy_hwnds
        seen = set()
        for hwnd, title, exe in targets:
            full = frame_rect(hwnd)
            if full[2] < 4 or full[3] < 4:
                continue
            rects = subtract_rect(full, self.reveal_rect)
            spots = self.spots.get(hwnd)
            if spots is None:
                spots = self.spots[hwnd] = []
            while len(spots) < len(rects):
                spots.append(Spot(self.root, self.skip))
                spot_hwnds.add(spots[-1].hwnd)
            while len(spots) > len(rects):
                spots.pop().destroy()
            copy = self.live_copy.copy_for(hwnd) if (live and self.live_copy) else None
            in_order = self._stacked_in_order(hwnd, spots, copy)
            for spot, (x, y, w, h) in zip(spots, rects):
                spot.show(x, y, w, h, self.cfg.get("blur_strength", 150), hwnd, spot_hwnds, keep_order=in_order)
            if live and self.live_copy and not in_order:
                # Same slot the blur panels just went into, so the copy lands right above them.
                prev = user32.GetWindow(hwnd, GW_HWNDPREV)
                while prev and prev in spot_hwnds:
                    prev = user32.GetWindow(prev, GW_HWNDPREV)
                self.live_copy.place(hwnd, prev)
            seen.add(hwnd)
        for hwnd in list(self.spots):
            if hwnd not in seen:
                for spot in self.spots.pop(hwnd):
                    spot.destroy()
        if self.live_copy:
            self.live_copy.set_targets(seen if live else ())
            self.live_showing = sum(1 for h in seen if live and self.live_copy.is_showing(h))
        self.covered = len(self.spots)


# ------------------------------------------------------------------ UI
# "Status ring + sections" design: a status card with a colored ring icon,
# card-style toggle-switch rows, and a footer credit line.

BG = "#0d1016"
CARD = "#15181f"
TEXT = "#e8eaf0"
MUTED = "#8b93a1"
MUTED2 = "#6b7280"
ACCENT = "#2b6cff"
GREEN = "#6fe39a"
AMBER = "#f0b429"
RED = "#ff7b7b"
MAKER = "M.Husnan"


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def make_toggle(parent, tkmod, get_state, on_click, w=34, h=18, label=""):
    # takefocus + a visible ring + Space/Enter make this reachable without a mouse - a Canvas
    # has no built-in accessible name, so label is also set as a hover tooltip-ish fallback via
    # the widget's own text in the row (toggle_row places a real Label next to it).
    c = tkmod.Canvas(parent, width=w + 4, height=h + 4, bg=CARD, highlightthickness=2,
                     highlightbackground=CARD, highlightcolor=ACCENT, cursor="hand2", takefocus=1)

    def redraw():
        c.delete("all")
        on = get_state()
        color = ACCENT if on else "#2a2f38"
        _round_rect(c, 3, 3, w + 1, h + 1, h / 2 - 1, fill=color, outline="")
        knob_x = w - h + 3 if on else 3
        c.create_oval(knob_x, 3, knob_x + h - 2, h + 1, fill="white", outline="")

    def clicked(_):
        on_click()
        redraw()

    c.bind("<Button-1>", clicked)
    c.bind("<space>", clicked)
    c.bind("<Return>", clicked)
    redraw()
    return c, redraw


WINDOW_W = 440
SCREEN_HEIGHT_OVERRIDE = None   # tests only: pretend the screen's work area is this tall


def blur_sample(w, h):
    """Returns make(strength) -> a PhotoImage of a blurred chat snippet under the blur panel's
    dark tint at that strength, or None if Pillow isn't available."""
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk
    except Exception:
        return None
    base = Image.new("RGB", (w, h), "#e9edef")
    d = ImageDraw.Draw(base)
    try:
        font = ImageFont.truetype("segoeui.ttf", 13)
    except Exception:
        font = ImageFont.load_default()
    d.rounded_rectangle((8, 6, 190, 34), 8, fill="#d9fdd3")
    d.text((16, 11), "Ali: see you at 5?", fill="#111b21", font=font)
    d.rounded_rectangle((w - 170, 6, w - 8, 34), 8, fill="#ffffff")
    d.text((w - 162, 11), "Bank OTP 4821", fill="#111b21", font=font)
    blurred = base.filter(ImageFilter.GaussianBlur(5))
    tint = Image.new("RGB", (w, h), "#101010")

    def make(strength):
        return ImageTk.PhotoImage(Image.blend(blurred, tint, max(0, min(255, strength)) / 255))
    return make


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
    global WINDOW_W

    # Text grows with Windows' display scaling (125%, 150%...) but pixel sizes don't, so a fixed
    # 440 px window cut text off at 150%. Scale the width the same way the text scales.
    WINDOW_W = int(440 * max(1.0, root.winfo_fpixels("1i") / 96))
    root.title(APP_NAME)
    root.geometry(f"{WINDOW_W}x200")
    root.configure(bg=BG)
    shield.skip.add(root.winfo_id())

    def hide_to_tray():
        root.withdraw()
        return True

    root.protocol("WM_DELETE_WINDOW", hide_to_tray)
    if background:
        root.withdraw()

    # Everything sits on a scrollable page, so the window is never taller than the screen's work
    # area (short laptop screens, 125%+ scaling) - it scrolls instead of running off the bottom.
    root.grid_rowconfigure(0, weight=1)
    root.grid_columnconfigure(0, weight=1)
    canvas = tk.Canvas(root, bg=BG, highlightthickness=0, bd=0)
    canvas.grid(row=0, column=0, sticky="nsew")
    from tkinter import ttk
    style = ttk.Style(root)
    style.theme_use("clam")   # the only built-in theme whose scrollbar colours can be changed
    style.configure("Dark.Vertical.TScrollbar", background="#2a2f38", troughcolor=BG, bordercolor=BG,
                    lightcolor="#2a2f38", darkcolor="#2a2f38", arrowcolor=MUTED, gripcount=0)
    style.map("Dark.Vertical.TScrollbar", background=[("active", "#3a404c")])
    vbar = ttk.Scrollbar(root, orient="vertical", command=canvas.yview, style="Dark.Vertical.TScrollbar")
    canvas.configure(yscrollcommand=vbar.set)
    page = tk.Frame(canvas, bg=BG)
    page_id = canvas.create_window(0, 0, window=page, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(page_id, width=e.width))
    page.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

    def on_wheel(e):
        if vbar.winfo_ismapped():
            canvas.yview_scroll(int(-e.delta / 120), "units")

    root.bind_all("<MouseWheel>", on_wheel)

    def fit_height():
        root.update_idletasks()
        want = page.winfo_reqheight()
        limit = max_window_height()
        if want > limit:
            vbar.grid(row=0, column=1, sticky="ns")
        else:
            vbar.grid_remove()
            canvas.yview_moveto(0)
        root.geometry(f"{WINDOW_W}x{min(want, limit)}")

    def card(parent=page, pady=(0, 10)):
        f = tk.Frame(parent, bg=CARD)
        f.pack(fill="x", padx=18, pady=pady)
        return f

    # header: this app's own icon + title
    header = tk.Frame(page, bg=BG)
    header.pack(fill="x", padx=18, pady=(18, 4))
    try:
        from PIL import ImageTk
        from icon import make_image
        app_icon_img = make_image(28)
        root._app_icon = ImageTk.PhotoImage(app_icon_img)
        tk.Label(header, image=root._app_icon, bg=BG).pack(side="left", padx=(0, 10))
    except Exception:
        badge = tk.Canvas(header, width=28, height=28, bg=BG, highlightthickness=0)
        badge.pack(side="left", padx=(0, 10))
        _round_rect(badge, 0, 0, 28, 28, 8, fill=ACCENT, outline="")
    tk.Label(header, text=APP_NAME, font=("Segoe UI", 16, "bold"), bg=BG, fg=TEXT).pack(side="left")

    # update bar: a clear blue strip with a Download button, not a small link that's easy to miss
    update_bar = tk.Frame(page, bg=ACCENT, cursor="hand2")
    update_text = tk.Label(update_bar, text="", bg=ACCENT, fg="white", font=("Segoe UI", 10, "bold"),
                           anchor="w", cursor="hand2")
    update_text.pack(side="left", padx=14, pady=10)
    update_btn = tk.Label(update_bar, text="Download", bg="white", fg=ACCENT, font=("Segoe UI", 9, "bold"),
                          padx=12, pady=3, cursor="hand2", takefocus=1)
    update_btn.pack(side="right", padx=12)

    def open_update(_=None):
        shield.start_update()

    for w in (update_bar, update_text, update_btn):
        w.bind("<Button-1>", open_update)
    update_btn.bind("<Return>", open_update)
    update_btn.bind("<space>", open_update)

    # hotkeys at a glance, instead of a paragraph nobody reads twice
    keys = tk.Frame(page, bg=BG)
    keys.pack(fill="x", padx=18, pady=(2, 4))
    for i, (key, what) in enumerate((("F9", "Sharing mode on / off - blurs private windows"),
                                     ("F8", "Hold to peek at everything"),
                                     ("F10", "Show just one area"))):
        tk.Label(keys, text=key, bg="#232731", fg=TEXT, font=("Consolas", 9, "bold"), width=4).grid(
            row=i, column=0, sticky="w", pady=2)
        tk.Label(keys, text=what, bg=BG, fg=MUTED, font=("Segoe UI", 9), anchor="w").grid(
            row=i, column=1, sticky="w", padx=(10, 0))
    tk.Label(page, text="Works with Zoom, Meet, AnyDesk and any other tool. Only your own keyboard "
                        "can use these keys - a remote viewer's are ignored.",
             bg=BG, fg=MUTED2, font=("Segoe UI", 8), justify="left", anchor="w",
             wraplength=WINDOW_W - 36).pack(fill="x", padx=18, pady=(2, 14))

    # status card: ring icon + two lines of text
    status_card = card(pady=(0, 10))
    ring = tk.Canvas(status_card, width=52, height=52, bg=CARD, highlightthickness=0)
    ring.pack(side="left", padx=14, pady=14)
    status_title = tk.Label(status_card, text="", font=("Segoe UI", 13, "bold"), bg=CARD, fg=TEXT, anchor="w")
    status_title.pack(side="top", anchor="w", pady=(14, 0))
    status_detail = tk.Label(status_card, text="", font=("Segoe UI", 10), bg=CARD, fg=GREEN, anchor="w")
    status_detail.pack(side="top", anchor="w", pady=(0, 14))
    # Shown only while the shield is switched off, so that state can't be missed or left on.
    turn_on = tk.Button(status_card, text="Turn on", bg=ACCENT, fg="white", activebackground="#4a82ff",
                        activeforeground="white", relief="flat", padx=12, pady=3, cursor="hand2",
                        font=("Segoe UI", 9, "bold"), command=lambda: toggle_enabled())

    # toggle rows
    def toggle_row(label, get_state, on_click, parent=page, note=None):
        row = card(parent, pady=(0, 8))
        sw, redraw = make_toggle(row, tk, get_state, on_click)
        sw.pack(side="right", padx=14, pady=10)
        text = tk.Frame(row, bg=CARD)
        text.pack(side="left", fill="x", expand=True, padx=(14, 0), pady=10)
        tk.Label(text, text=label, bg=CARD, fg=TEXT, font=("Segoe UI", 10), anchor="w").pack(fill="x")
        if note:
            tk.Label(text, text=note, bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w", justify="left",
                     wraplength=WINDOW_W - 130).pack(fill="x", pady=(2, 0))
        return redraw

    redraw_sharing = toggle_row("Sharing mode  (F9)", lambda: shield.cfg.get("sharing_mode", False),
                                 shield.toggle_sharing_mode)
    # Peek and Selective Reveal as buttons: peek is held, like F8, not switched on and forgotten.
    actions = tk.Frame(page, bg=BG)
    actions.pack(fill="x", padx=18, pady=(0, 8))
    actions.grid_columnconfigure(0, weight=1, uniform="a")
    actions.grid_columnconfigure(1, weight=1, uniform="a")

    def action_button(col, text):
        b = tk.Label(actions, text=text, bg=CARD, fg=TEXT, font=("Segoe UI", 9), pady=9, cursor="hand2",
                     takefocus=1)
        b.grid(row=0, column=col, sticky="ew", padx=(0, 4) if col == 0 else (4, 0))
        b.bind("<Enter>", lambda e: b.config(bg="#1d212a"))
        b.bind("<Leave>", lambda e: b.config(bg=CARD))
        return b

    peek_btn = action_button(0, "Hold to peek  (F8)")
    peek_btn.bind("<ButtonPress-1>", lambda e: shield._set_peek(True))
    peek_btn.bind("<ButtonRelease-1>", lambda e: shield._set_peek(False))
    reveal_btn = action_button(1, "Show one area  (F10)")
    for seq in ("<Button-1>", "<space>", "<Return>"):
        reveal_btn.bind(seq, lambda e: shield.toggle_reveal_select())

    def toggle_enabled():
        shield.cfg["enabled"] = not shield.cfg["enabled"]
        save_settings(shield.cfg)
        shield._update_tray()

    def toggle_capture_exclude():
        shield.cfg["capture_exclude"] = not shield.cfg.get("capture_exclude", False)
        save_settings(shield.cfg)

    redraw_capture = toggle_row("Live copy: clear for me, blurred for viewers",
                                 lambda: shield.cfg.get("capture_exclude", False), toggle_capture_exclude,
                                 note="You keep reading WhatsApp normally while Zoom, Meet, Teams and "
                                      "AnyDesk see the blur. Needs Windows 10 (2004) or newer - on older "
                                      "Windows you get the plain blur.")

    # Advanced: settings most people set once, folded away so the window stays short.
    adv_head = tk.Label(page, text="", bg=BG, fg=MUTED, font=("Segoe UI", 10, "bold"),
                        cursor="hand2", anchor="w", takefocus=1)
    adv_head.pack(fill="x", padx=18, pady=(6, 8))
    adv = tk.Frame(page, bg=BG)

    adv_open = [False]

    def toggle_advanced(_=None):
        adv_open[0] = not adv_open[0]
        if adv_open[0]:
            adv.pack(fill="x", after=adv_head)
        else:
            adv.pack_forget()
        adv_head.config(text=("▾  Advanced settings" if adv_open[0] else "▸  Advanced settings"))
        fit_height()

    adv_head.config(text="▸  Advanced settings")
    for seq in ("<Button-1>", "<space>", "<Return>"):
        adv_head.bind(seq, toggle_advanced)
    root._toggle_advanced = toggle_advanced

    # blur strength card
    strength_card = card(adv, pady=(0, 10))
    tk.Label(strength_card, text="Blur strength", bg=CARD, fg=TEXT, font=("Segoe UI", 10)).pack(
        anchor="w", padx=14, pady=(10, 0))
    # A small sample of what viewers see, instead of a bare number: a blurred chat line under the
    # same dark tint the blur panel uses (its alpha is the strength).
    preview = tk.Label(strength_card, bg=CARD, bd=0)
    preview.pack(padx=14, pady=(6, 0))
    sample = blur_sample(WINDOW_W - 64, 40)

    def on_strength(v):
        shield.cfg["blur_strength"] = int(float(v))
        save_settings(shield.cfg)
        if sample is not None:
            root._blur_preview = sample(int(float(v)))
            preview.config(image=root._blur_preview)

    strength = tk.Scale(strength_card, from_=80, to=255, orient="horizontal", bg=CARD, fg=TEXT,
                        highlightthickness=0, troughcolor="#2a2f38", bd=0, length=WINDOW_W - 64,
                        showvalue=0, command=on_strength)
    strength.set(int(shield.cfg.get("blur_strength", 150)))
    strength.pack(padx=14, pady=(6, 0))
    ends = tk.Frame(strength_card, bg=CARD)
    ends.pack(fill="x", padx=14, pady=(0, 10))
    tk.Label(ends, text="Lighter", bg=CARD, fg=MUTED2, font=("Segoe UI", 8)).pack(side="left")
    tk.Label(ends, text="Solid cover", bg=CARD, fg=MUTED2, font=("Segoe UI", 8)).pack(side="right")
    on_strength(strength.get())

    # lists card
    lists_card = card(adv, pady=(0, 10))
    saved = tk.Label(lists_card, text="", bg=CARD, fg=GREEN, font=("Segoe UI", 8))

    def flash_saved():
        saved.config(text="Saved")
        root.after(1200, lambda: saved.config(text=""))

    # Apps: picked from the apps that are open right now, so nobody has to know "WhatsApp.Root.exe".
    apps_head = tk.Frame(lists_card, bg=CARD)
    apps_head.pack(fill="x", padx=14, pady=(10, 2))
    tk.Label(apps_head, text="Apps that are always blurred", bg=CARD, fg=MUTED,
             font=("Segoe UI", 9)).pack(side="left")
    saved.pack(in_=apps_head, side="right")
    apps_box = tk.Frame(lists_card, bg=CARD)
    apps_box.pack(fill="x", padx=14)

    def set_apps(names):
        shield.cfg["private_processes"] = names
        save_settings(shield.cfg)
        render_apps()
        flash_saved()

    def render_apps():
        for c in apps_box.winfo_children():
            c.destroy()
        for name in shield.cfg["private_processes"]:
            row = tk.Frame(apps_box, bg="#1d2026")
            row.pack(fill="x", pady=1)
            tk.Label(row, text=name, bg="#1d2026", fg=TEXT, font=("Segoe UI", 9)).pack(side="left", padx=8, pady=3)
            x = tk.Label(row, text="✕", bg="#1d2026", fg=MUTED, cursor="hand2", font=("Segoe UI", 9))
            x.pack(side="right", padx=8)
            x.bind("<Button-1>", lambda e, n=name: set_apps([p for p in shield.cfg["private_processes"] if p != n]))
        fit_height()

    def pick_app():
        have = {p.lower() for p in shield.cfg["private_processes"]}
        # never offer this app itself or parts of Windows (blurring Explorer would cover the desktop)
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
        tk.Label(top, text="Pick an open app to always blur:", bg=BG, fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=14, pady=(12, 6))
        lb = tk.Listbox(top, bg=CARD, fg=TEXT, selectbackground=ACCENT, relief="flat", height=10, width=48,
                        font=("Segoe UI", 9), activestyle="none", highlightthickness=0)
        items = sorted(found.values(), key=lambda v: v[0].lower())
        for exe, title in items:
            lb.insert("end", f"{exe}   -   {title[:40]}")
        lb.pack(padx=14)
        tk.Label(top, text="Or type a program name (for example Slack.exe):", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(10, 2))
        entry = tk.Entry(top, bg=CARD, fg=TEXT, insertbackground="white", relief="flat", font=("Segoe UI", 9))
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
        tk.Button(row, text="Add", command=add, bg=ACCENT, fg="white", relief="flat", padx=14).pack(side="right")
        tk.Button(row, text="Cancel", command=top.destroy, bg="#2a2f38", fg="white", relief="flat",
                  padx=10).pack(side="right", padx=8)
        root._add_app_window = top

    tk.Button(lists_card, text="+  Add an app", command=pick_app, bg="#2a2f38", fg="white", relief="flat",
              padx=10, pady=3, cursor="hand2").pack(anchor="w", padx=14, pady=(6, 0))

    # Browser keywords: plain text, saved on its own a moment after typing stops.
    tk.Label(lists_card, text="Browser tabs are blurred when their title has one of these words "
                              "(one per line):", bg=CARD, fg=MUTED, anchor="w", justify="left",
             wraplength=WINDOW_W - 90, font=("Segoe UI", 9)).pack(fill="x", padx=14, pady=(12, 2))
    b_titles = tk.Text(lists_card, height=4, bg="#1d2026", fg=TEXT, insertbackground="white", relief="flat",
                       font=("Consolas", 9))
    b_titles.pack(fill="x", padx=14, pady=(0, 12))
    b_titles.insert("1.0", "\n".join(shield.cfg["private_title_keywords"]))
    pending = [None]

    def save_keywords(_=None):
        pending[0] = None
        words = [l.strip() for l in b_titles.get("1.0", "end").splitlines() if l.strip()]
        if words != shield.cfg["private_title_keywords"]:
            shield.cfg["private_title_keywords"] = words
            save_settings(shield.cfg)
            flash_saved()

    def keywords_changed(_=None):
        if pending[0]:
            root.after_cancel(pending[0])
        pending[0] = root.after(700, save_keywords)

    b_titles.bind("<KeyRelease>", keywords_changed)
    b_titles.bind("<FocusOut>", save_keywords)
    render_apps()

    redraw_startup = toggle_row("Start with Windows", startup_enabled, lambda: set_startup(not startup_enabled()),
                                parent=adv)
    redraw_enabled = toggle_row("Shield switched on", lambda: shield.cfg["enabled"], toggle_enabled, parent=adv,
                                note="Keep this on. When it is off nothing is ever blurred and F9 does nothing.")

    tk.Label(page, text="Closing this window keeps the app running in the system tray.",
             bg=BG, fg=MUTED2, font=("Segoe UI", 8), justify="center").pack(pady=(6, 0))

    credit = tk.Frame(page, bg=BG)
    credit.pack(pady=(4, 12))
    try:
        from PIL import Image, ImageTk
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        hx_img = Image.open(os.path.join(base, "hx_logo.png")).resize((16, 16), Image.LANCZOS)
        root._hx_logo = ImageTk.PhotoImage(hx_img)
        tk.Label(credit, image=root._hx_logo, bg=BG).pack(side="left", padx=(0, 4))
    except Exception:
        pass
    tk.Label(credit, text=f"By {MAKER}", bg=BG, fg=MUTED2, font=("Segoe UI", 8, "bold")).pack(side="left")

    def refresh():
        for fn in (redraw_sharing, redraw_enabled, redraw_capture, redraw_startup):
            fn()
        reveal_btn.config(text="Cover the area again  (F10)" if shield.reveal_rect is not None
                          else "Show one area  (F10)")
        peek_btn.config(fg=AMBER if shield.paused else TEXT)
        ring.delete("all")
        if not shield.hook_ok:
            color, title, detail = RED, "Hotkeys unavailable", "F8/F9/F10 won't respond - restart the app"
        elif not shield.cfg["enabled"]:
            color, title, detail = RED, "Shield switched off", "Nothing is blurred, F9 does nothing"
        elif not shield.cfg.get("sharing_mode", False):
            color, title, detail = MUTED2, "Sharing mode off", "Press F9 before you share"
        elif shield.paused:
            color, title, detail = AMBER, "Peeking", "Visible to you and anyone sharing"
        elif shield.reveal_rect is not None:
            color, title, detail = AMBER, "Showing a selected area", "Press F10 again to re-cover it"
        elif shield.cfg.get("capture_exclude", False) and shield.live_copy and shield.live_copy.supported is False:
            color, title, detail = GREEN, "Protected", (f"Blurring {windows(shield.covered)} - live copy "
                                                        "needs a newer Windows")
        elif shield.cfg.get("capture_exclude", False) and shield.live_showing:
            color, title, detail = GREEN, "Protected", (f"{windows(shield.live_showing)} clear for you, "
                                                        "blurred for viewers")
        elif shield.covered:
            color, title, detail = GREEN, "Protected", f"Blurring {windows(shield.covered)}"
        else:
            color, title, detail = GREEN, "Protected", "Nothing private open right now"
        ring.create_oval(4, 4, 48, 48, outline=color, width=3)
        if color == GREEN:
            ring.create_line(16, 27, 23, 34, 36, 18, fill=color, width=3, capstyle="round", joinstyle="round")
        elif color == AMBER:
            ring.create_line(26, 15, 26, 30, fill=color, width=3, capstyle="round")
            ring.create_oval(24, 34, 28, 38, fill=color, outline="")
        else:
            ring.create_line(18, 18, 34, 34, fill=color, width=3, capstyle="round")
            ring.create_line(34, 18, 18, 34, fill=color, width=3, capstyle="round")
        status_title.config(text=title)
        status_detail.config(text=detail, fg=color)
        if shield.cfg["enabled"]:
            turn_on.place_forget()
        elif not turn_on.winfo_ismapped():
            turn_on.place(relx=1.0, rely=0.5, x=-14, anchor="e")

        was_mapped = update_bar.winfo_ismapped()
        if shield.update_info:
            tag = shield.update_info[0]
            state = shield.update_state
            if state and state[0] == "ready":
                shield.finish_update()
                state = shield.update_state
            if state and state[0] == "downloading":
                text, button = f"Downloading {tag}...  {int(state[1] * 100)}%", None
            elif state and state[0] in ("ready", "installing"):
                text, button = f"Installing {tag} - the app will restart", None
            elif state and state[0] == "failed":
                text, button = "Update didn't download", "Open page"
            else:
                text, button = f"New version {tag} is ready", "Update now" if (
                    shield.update_info[2] and updater.can_self_update()) else "Download"
            update_text.config(text=text)
            if button:
                update_btn.config(text=button)
                if not update_btn.winfo_ismapped():
                    update_btn.pack(side="right", padx=12)
            else:
                update_btn.pack_forget()
            if not was_mapped:
                update_bar.pack(fill="x", padx=18, pady=(4, 10), before=keys)
            if not shield._update_toasted:
                shield._update_toasted = True
                shield.show_toast(f"Update available: {tag}", ACCENT)
        elif was_mapped:
            update_bar.pack_forget()
        if shield.update_info is not None and not was_mapped:
            fit_height()

        root.after(300, refresh)

    refresh()
    fit_height()
    return root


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
        pystray.MenuItem("Shield switched on", lambda *_: (shield.cfg.__setitem__("enabled", not shield.cfg["enabled"]),
                                                save_settings(shield.cfg)),
                         checked=lambda item: shield.cfg["enabled"]),
        pystray.MenuItem("Start with Windows", lambda *_: set_startup(not startup_enabled()),
                         checked=lambda item: startup_enabled()),
        pystray.MenuItem(lambda item: f"Update available: {shield.update_info[0]}"
                         if shield.update_info else "Check for Updates",
                         lambda *_: shield._pending.put("update") if shield.update_info
                         else webbrowser.open(f"https://github.com/{UPDATE_REPO}/releases/latest")),
        pystray.MenuItem("Quit", quit_app),
    )
    on = shield.cfg.get("sharing_mode", False)
    tray = pystray.Icon(APP_ID, make_image(64, badge=("on" if on else "off")),
                        f"{APP_NAME} - {'Sharing Mode ON' if on else 'Sharing Mode off'}", menu)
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


def uninstall():
    import shutil
    import winreg
    if getattr(sys, "frozen", False):
        subprocess.run(["taskkill", "/F", "/IM", os.path.basename(sys.executable), "/FI", f"PID ne {os.getpid()}"],
                       capture_output=True, creationflags=0x08000000)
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
        d = os.path.dirname(sys.executable)
        subprocess.Popen(f'cmd /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{d}"', shell=True, creationflags=0x08000000)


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
    threading.Thread(target=lambda: stop.wait(60) or updater.cleanup_downloads(), daemon=True).start()

    # tick() creates/moves/destroys real Tkinter windows (the blur Spots) - Tcl/Tk is not
    # thread-safe, so this must run on the SAME thread as root.mainloop(), scheduled via
    # root.after() rather than a background thread with its own timer. Doing Tk work from a
    # separate thread (the old approach) corrupts Tcl's internal state and crashes the app -
    # worse the more often Spots are created/destroyed, which Selective Reveal and the
    # capture-exclude mode both do far more than the original single-Spot-per-window design.
    def tick_loop():
        if stop.is_set():
            return
        try:
            if shield.run_pending_hotkey_actions():
                return   # "quit" destroyed the root window - mainloop is ending
            shield.tick()
        except Exception:
            pass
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
