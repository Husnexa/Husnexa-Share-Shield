"""
Covers: what sits on top of each private window while Sharing Mode is on.

    [ live copy ]       our window, hidden from screen capture -> only you see it
    [ "Private" panel ]  our window, captured                   -> viewers see this
    [ real window ]

Both are plain Win32 windows OWNED by the private window. Windows keeps owned windows right
above their owner and raises them together with it in one step: when you click WhatsApp and it
comes to the front, the panel and the copy come with it. Earlier versions re-stacked them up to
50 ms later, and screen sharing could catch the real window in that gap (a flash on Meet).

The live copy is a DWM thumbnail - the same live picture Windows uses for Alt+Tab previews,
drawn by the graphics card straight from the real window. Nothing is copied by the CPU and the
real app is never asked to repaint, so WhatsApp and Chrome stay responsive. Windows only lets a
program hide its OWN windows from capture, which is why a copy is used.

Both windows are click-through, so clicks and keys still go to the real window underneath. The
panel has no blur effect on purpose: any Windows blur on a window above WhatsApp's new app stops
its clicks from working.

Safety rule: a copy is only made after Windows confirmed it is hidden from capture. If that
fails (older Windows) there is no copy and you see the panel too - viewers never see the window.

The windows live on one background thread with its own message loop. (Owned windows of another
program share input with their owner's thread; a thread that only pumps messages keeps that
harmless.) The Tk thread only says WHICH windows to cover (cover()). Where they are is measured
here, right before the covers are placed, so the panel viewers see follows a dragged window as
closely as the copy does. covered() says which windows really are covered, so the app never has
to assume it.
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT), ("fRestore", wt.BOOL),
                ("fIncUpdate", wt.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [("dwFlags", wt.DWORD), ("rcDestination", wt.RECT), ("rcSource", wt.RECT),
                ("opacity", ctypes.c_ubyte), ("fVisible", wt.BOOL), ("fSourceClientAreaOnly", wt.BOOL)]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ctypes.c_ubyte, wt.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.GetWindowDisplayAffinity.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowDisplayAffinity.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.MsgWaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.c_void_p, wt.BOOL, wt.DWORD, wt.DWORD]
user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wt.HDC
user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
gdi32.CreateSolidBrush.argtypes = [wt.COLORREF]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
dwmapi.DwmRegisterThumbnail.argtypes = [wt.HWND, wt.HWND, ctypes.POINTER(wt.HANDLE)]
dwmapi.DwmRegisterThumbnail.restype = ctypes.c_long
dwmapi.DwmUnregisterThumbnail.argtypes = [wt.HANDLE]
dwmapi.DwmUnregisterThumbnail.restype = ctypes.c_long
dwmapi.DwmUpdateThumbnailProperties.argtypes = [wt.HANDLE, ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES)]
dwmapi.DwmUpdateThumbnailProperties.restype = ctypes.c_long
user32.UpdateWindow.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
dwmapi.DwmFlush.argtypes = []
dwmapi.DwmFlush.restype = ctypes.c_long

WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
EX_STYLE = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
WDA_EXCLUDEFROMCAPTURE = 0x11
LWA_ALPHA = 0x2
SW_HIDE = 0
GW_HWNDPREV = 3
PM_REMOVE = 0x1
QS_ALLINPUT = 0x04FF
WM_PAINT, WM_ERASEBKGND, WM_NCHITTEST = 0x000F, 0x0014, 0x0084
HTTRANSPARENT = -1
DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x1, 0x4, 0x20
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x4, 0x10, 0x40
DWM_TNP_RECTDESTINATION, DWM_TNP_RECTSOURCE, DWM_TNP_OPACITY, DWM_TNP_VISIBLE, DWM_TNP_SOURCECLIENTAREAONLY = \
    0x1, 0x2, 0x4, 0x8, 0x10
DWMWA_EXTENDED_FRAME_BOUNDS = 9
FPS = 60            # how often covers follow their window when it moves or resizes
KEEP_HIDDEN = 120   # seconds a no-longer-private window keeps its hidden covers for reuse
PANEL_CLASS = "HusnexaShareShieldPanel"
COPY_CLASS = "HusnexaShareShieldLiveCopy"
PANEL_BG = 0x38302B      # COLORREF (BGR) of #2b3038
PANEL_FG = 0xB2A39A      # #9aa3b2
PANEL_TEXT = "\U0001F512  Private"


def _window_rect(hwnd):
    r = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def _frame_rect(hwnd):
    """The visible window frame, without Windows 10/11's invisible resize borders."""
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r),
                                    ctypes.sizeof(r)) != 0:
        return _window_rect(hwnd)
    return r.left, r.top, r.right, r.bottom


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def subtract_rect(full, hole):
    """Split `full` (x,y,w,h) into up to 4 rects that cover it minus `hole` - a picture-frame
    mask, used to leave a hand-picked area of a private window uncovered (Selective Reveal)."""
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


def _new_window(cls, owner, hinst, ours=()):
    """A hidden, click-through, never-activated popup owned by `owner`, stacked right above it
    (a new window would otherwise start on top of every other window). `ours`: our windows
    already above the owner - the new one goes above them."""
    hwnd = user32.CreateWindowExW(EX_STYLE, cls, "", WS_POPUP, 0, 0, 1, 1, owner, None, hinst, None)
    if hwnd:
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        prev = user32.GetWindow(owner, GW_HWNDPREV)
        while prev and (prev in ours or prev == hwnd):
            prev = user32.GetWindow(prev, GW_HWNDPREV)
        user32.SetWindowPos(hwnd, prev, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    return hwnd


class _Copy:
    """The live copy for one target window. Used only on the manager's thread."""

    def __init__(self, target, hinst, ours=()):
        self.target = target
        self.hwnd = _new_window(COPY_CLASS, target, hinst, ours)
        self.excluded = False
        self.thumb = None
        self.ready = False
        self._geom = None
        if not self.hwnd:
            return
        # Hidden from capture BEFORE it is ever shown, and read back to be sure.
        cur = wt.DWORD()
        self.excluded = bool(user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
                             and user32.GetWindowDisplayAffinity(self.hwnd, ctypes.byref(cur))
                             and cur.value == WDA_EXCLUDEFROMCAPTURE)
        if self.excluded:
            thumb = wt.HANDLE()
            if dwmapi.DwmRegisterThumbnail(self.hwnd, target, ctypes.byref(thumb)) == 0:
                self.thumb = thumb

    def hide(self):
        if self.ready and user32.IsWindow(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_HIDE)
        self.ready = False
        self._geom = None

    def show(self, wr, fr):
        """Keep the copy exactly over the window's frame and showing; hide it if that fails."""
        if not self.thumb:
            self.hide()
            return
        fw, fh = fr[2] - fr[0], fr[3] - fr[1]
        if (wr, fr) != self._geom:
            sx, sy = fr[0] - wr[0], fr[1] - wr[1]   # skip the invisible resize borders
            props = DWM_THUMBNAIL_PROPERTIES(
                DWM_TNP_RECTDESTINATION | DWM_TNP_RECTSOURCE | DWM_TNP_OPACITY | DWM_TNP_VISIBLE
                | DWM_TNP_SOURCECLIENTAREAONLY,
                wt.RECT(0, 0, fw, fh), wt.RECT(sx, sy, sx + fw, sy + fh), 255, True, False)
            if dwmapi.DwmUpdateThumbnailProperties(self.thumb, ctypes.byref(props)) != 0:
                self.hide()
                return
            self._geom = (wr, fr)
        # NOZORDER: it was created after the panels, so it is already above them.
        user32.SetWindowPos(self.hwnd, None, fr[0], fr[1], fw, fh,
                            SWP_NOZORDER | SWP_NOACTIVATE | (0 if self.ready else SWP_SHOWWINDOW))
        self.ready = True

    def destroy(self):
        if self.thumb:
            dwmapi.DwmUnregisterThumbnail(self.thumb)
            self.thumb = None
        if self.hwnd and user32.IsWindow(self.hwnd):
            user32.DestroyWindow(self.hwnd)
        self.hwnd = None


class _Cover:
    """Everything on top of one target window: its panel(s) and, if wanted, its live copy."""

    def __init__(self, target):
        self.target = target
        self.panels = []
        self.copy = None
        self.shown = False
        self.ok = False            # nothing of the window is open to viewers right now
        self.idle_since = None

    def alive(self):
        # Our windows are destroyed together with their owner when it closes.
        return user32.IsWindow(self.target)

    def hide(self):
        for p in self.panels:
            if user32.IsWindow(p):
                user32.ShowWindow(p, SW_HIDE)
        if self.copy:
            self.copy.hide()
        self.shown = False

    def show(self, hole, live, mgr):
        """Cover the window where it is right now, except `hole` (Selective Reveal)."""
        self.ok = False
        if user32.IsIconic(self.target):
            if self.shown:
                self.hide()
            self.ok = True             # minimized: there is nothing to see
            return
        wr, fr = _window_rect(self.target), _frame_rect(self.target)
        if not wr or not fr:
            self.hide()
            return
        full = (fr[0], fr[1], fr[2] - fr[0], fr[3] - fr[1])
        if full[2] < 4 or full[3] < 4:
            self.hide()
            self.ok = True
            return
        rects = subtract_rect(full, hole)
        fresh = not self.shown
        new = set()
        while len(self.panels) < len(rects):
            p = _new_window(PANEL_CLASS, self.target, mgr.hinst)   # right above the window: under the copy
            if not p:
                break
            self.panels.append(p)
            new.add(p)
        if live and self.copy is None and mgr.supported is not False:
            copy = _Copy(self.target, mgr.hinst, set(self.panels))
            if copy.excluded:
                mgr.supported = True
                self.copy = copy
            else:
                made = bool(copy.hwnd)
                copy.destroy()
                if made:
                    mgr.supported = False   # never show a copy Windows won't hide
                # else the window itself couldn't be made just now: try again next frame
        if fresh and live and self.copy:
            # Coming back (e.g. switching to a private browser tab): show the copy first and let
            # Windows draw one frame of it, so the panel underneath never flashes at the user.
            self.copy.show(wr, fr)
            dwmapi.DwmFlush()
        placed = 0
        for p, (x, y, w, h) in zip(self.panels, rects):
            if user32.SetWindowPos(p, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW) \
                    and user32.IsWindowVisible(p):
                placed += 1
            if fresh or p in new:
                user32.UpdateWindow(p)   # painted at once, never shown blank
        # Only once the panels above are in place: dropping them first would open a gap.
        while len(self.panels) > len(rects):
            user32.DestroyWindow(self.panels.pop())
        self.shown = True
        self.ok = placed == len(rects)
        if self.copy:
            if live:
                self.copy.show(wr, fr)
            else:
                self.copy.hide()

    def copy_showing(self):
        return bool(self.shown and self.copy and self.copy.ready)

    def hwnds(self):
        return set(self.panels) | ({self.copy.hwnd} if self.copy and self.copy.hwnd else set())

    def destroy(self):
        if self.copy:
            self.copy.destroy()
        for p in self.panels:
            if user32.IsWindow(p):
                user32.DestroyWindow(p)
        self.panels = []


def _panel_proc(hwnd, msg, wp, lp):
    if msg == WM_NCHITTEST:
        return HTTRANSPARENT
    if msg == WM_ERASEBKGND:
        return 1
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        rc = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rc))
        user32.FillRect(hdc, ctypes.byref(rc), _GDI["brush"])
        old = gdi32.SelectObject(hdc, _GDI["font"])
        gdi32.SetTextColor(hdc, PANEL_FG)
        gdi32.SetBkMode(hdc, 1)   # TRANSPARENT
        user32.DrawTextW(hdc, PANEL_TEXT, -1, ctypes.byref(rc), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
        gdi32.SelectObject(hdc, old)
        user32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    return user32.DefWindowProcW(hwnd, msg, wp, lp)


_GDI = {}
# Window classes live as long as the process, so their callbacks must too: a second Covers (after
# a failed update, or when the worker had to be restarted) uses the classes the first registered.
_PROCS = {PANEL_CLASS: WNDPROC(_panel_proc),
          COPY_CLASS: WNDPROC(lambda h, m, w, l: HTTRANSPARENT if m == WM_NCHITTEST
                              else user32.DefWindowProcW(h, m, w, l))}


class Covers:
    """Runs the cover windows on their own thread. Thread-safe API for the Tk thread.

    decide(title, exe): is a browser window with this tab title private? Asked here when the
    title of a watched window changes, so a private tab is covered on the next frame."""

    STALE = 1.5                     # no sign of life from the worker for this long: trust nothing

    def __init__(self, decide=None):
        self._lock = threading.Lock()
        self._decide = decide
        self._wanted = frozenset()  # target hwnds
        self._hole = None           # (x, y, w, h) left open, or None
        self._watch = {}            # hwnd -> (title, exe) of browser windows not private so far
        self._ok = frozenset()      # target hwnds that really are covered
        self._beat = time.perf_counter()
        self._live = False
        self._covers = {}           # target hwnd -> _Cover (owned by the worker thread)
        self._info = {}             # target hwnd -> copy showing, snapshot for the Tk thread
        self._hwnds = set()
        self.supported = None       # None = not known yet, False = Windows refused exclusion
        self.hinst = kernel32.GetModuleHandleW(None)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="covers", daemon=True)
        self._thread.start()

    # ---- called from the Tk thread
    def cover(self, wanted, live, hole=None, watch=None):
        """wanted: the hwnds to cover. Windows not in it are uncovered."""
        with self._lock:
            self._wanted = frozenset(wanted)
            self._live = bool(live)
            self._hole = hole
            self._watch = dict(watch or {})
        self._wake.set()

    def covered(self):
        """The windows whose panels are really on screen (or that show nothing). Empty when the
        worker has died or hangs."""
        with self._lock:
            if not self._thread.is_alive() or time.perf_counter() - self._beat > self.STALE:
                return frozenset()
            return self._ok

    def alive(self):
        return self._thread.is_alive()

    def hwnds(self):
        with self._lock:
            return set(self._hwnds)

    def copies_showing(self):
        with self._lock:
            return sum(1 for showing in self._info.values() if showing)

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=2)

    # ---- worker thread
    def _run(self):
        if not _GDI:
            _GDI["brush"] = gdi32.CreateSolidBrush(PANEL_BG)
            _GDI["font"] = gdi32.CreateFontW(-22, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        for cls, proc in _PROCS.items():
            wc = WNDCLASSW(0, proc, 0, 0, self.hinst, None, None, None, None, cls)
            user32.RegisterClassW(ctypes.byref(wc))   # fails harmlessly if already registered
        msg = wt.MSG()
        try:
            while not self._stop.is_set():
                start = time.perf_counter()
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                self._wake.clear()
                with self._lock:
                    wanted, live, hole, watch = set(self._wanted), self._live, self._hole, self._watch
                wanted.update(self._turned_private(watch))
                for target in list(self._covers):
                    cover = self._covers[target]
                    if not cover.alive():
                        self._covers.pop(target).destroy()
                    elif target not in wanted:
                        if cover.shown:
                            cover.hide()   # kept for when the window is private again
                        if cover.idle_since is None:
                            cover.idle_since = start
                        elif start - cover.idle_since > KEEP_HIDDEN:
                            self._covers.pop(target).destroy()
                for target in wanted:
                    cover = self._covers.get(target)
                    if cover is None:
                        if not user32.IsWindow(target):
                            continue
                        cover = self._covers[target] = _Cover(target)
                    cover.idle_since = None
                    try:
                        cover.show(hole, live, self)
                    except Exception:
                        cover.ok = False   # reported as not covered; the other windows go on
                with self._lock:
                    self._ok = frozenset(t for t in wanted if t in self._covers and self._covers[t].ok)
                    self._beat = time.perf_counter()
                    self._info = {t: c.copy_showing() for t, c in self._covers.items()}
                    self._hwnds = set().union(*(c.hwnds() for c in self._covers.values())) \
                        if self._covers else set()
                # Sleep until the next frame, waking early for new orders or window messages.
                left = max(0.0, 1.0 / FPS - (time.perf_counter() - start))
                user32.MsgWaitForMultipleObjects(0, None, False, int(left * 1000), QS_ALLINPUT)
        finally:
            for cover in self._covers.values():
                cover.destroy()
            self._covers.clear()
            with self._lock:
                self._info = {}
                self._ok = frozenset()
                self._hwnds = set()

    def _turned_private(self, watch):
        """Browser windows that switched to a private tab since the Tk thread last looked."""
        out = set()
        for hwnd, (old, exe) in watch.items():
            title = _title(hwnd)
            if title and title != old:
                try:
                    if self._decide and self._decide(title, exe):
                        out.add(hwnd)
                except Exception:
                    out.add(hwnd)          # can't tell: hide it
        return out
