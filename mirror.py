"""
Live copy: keep a private window readable for the person at the PC while screen-sharing and
remote-access tools see it blurred.

Windows only lets a program hide its OWN windows from screen capture
(SetWindowDisplayAffinity + WDA_EXCLUDEFROMCAPTURE), never WhatsApp's. So instead:

    [ live copy of WhatsApp ]   our own window, hidden from capture  -> you see this
    [ blur panel (Spot)      ]   normal window, captured             -> viewers see this
    [ real WhatsApp window   ]

Each frame the real window is copied with PrintWindow(PW_RENDERFULLCONTENT), which renders it
even while covered, and painted into a click-through layered window placed just above the
blur panel. Clicks and keys still go to the real WhatsApp underneath.

Safety rule: the copy is only ever shown after Windows has confirmed it is excluded from
capture. If that fails (older Windows), no copy is made and the blur panel alone protects the
window. If a frame can't be copied, the copy is hidden and the user sees the blur too - the
window is never exposed to viewers either way.

All copy windows live on one background thread with its own message loop; they never touch
Tk. The Tk main thread only tells it which windows to copy (set_targets) and puts each copy in
the right place in the stacking order (place).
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


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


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
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.GetWindowDisplayAffinity.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowDisplayAffinity.restype = wt.BOOL
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
                                       wt.HDC, ctypes.POINTER(wt.POINT), wt.COLORREF,
                                       ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
user32.UpdateLayeredWindow.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFOHEADER), wt.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE

WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11
PW_RENDERFULLCONTENT = 0x2
ULW_ALPHA = 0x2
SW_HIDE = 0
PM_REMOVE = 0x1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_ASYNCWINDOWPOS = 0x1, 0x2, 0x10, 0x40, 0x4000
DWMWA_EXTENDED_FRAME_BOUNDS = 9
FPS = 30
FAIL_GRACE = 0.5   # seconds a copy keeps its last frame when copying the window fails
CLASS_NAME = "HusnexaShareShieldLiveCopy"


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


class _Copy:
    """One live-copy window for one target window. Used only on the manager's thread."""

    def __init__(self, target, hinst):
        self.target = target
        self.hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            CLASS_NAME, "", WS_POPUP, 0, 0, 1, 1, None, None, hinst, None)
        self.excluded = False
        if self.hwnd:
            # Exclude BEFORE the window is ever shown, and read it back to be sure.
            cur = wt.DWORD()
            self.excluded = bool(user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
                                 and user32.GetWindowDisplayAffinity(self.hwnd, ctypes.byref(cur))
                                 and cur.value == WDA_EXCLUDEFROMCAPTURE)
        self.ready = False      # a frame is painted and the window may be shown
        self._fail_since = None
        self._size = None
        self._dc = self._bmp = self._old = None

    def _ensure_buffer(self, w, h):
        if self._size == (w, h):
            return True
        self._free_buffer()
        screen = user32.GetDC(None)
        try:
            self._dc = gdi32.CreateCompatibleDC(screen)
        finally:
            user32.ReleaseDC(None, screen)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        self._bmp = gdi32.CreateDIBSection(self._dc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        if not self._dc or not self._bmp:
            self._free_buffer()
            return False
        self._old = gdi32.SelectObject(self._dc, self._bmp)
        self._size = (w, h)
        return True

    def _free_buffer(self):
        if self._dc and self._old:
            gdi32.SelectObject(self._dc, self._old)
        if self._bmp:
            gdi32.DeleteObject(self._bmp)
        if self._dc:
            gdi32.DeleteDC(self._dc)
        self._dc = self._bmp = self._old = None
        self._size = None

    def hide(self):
        if self.ready:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.ready = False

    def render(self):
        """Copy one frame of the target into this window. Hides the copy if anything fails."""
        if not self.excluded or not user32.IsWindow(self.target) or user32.IsIconic(self.target):
            self.hide()
            return
        wr, fr = _window_rect(self.target), _frame_rect(self.target)
        if not wr or not fr:
            self.hide()
            return
        ww, wh = wr[2] - wr[0], wr[3] - wr[1]
        fw, fh = fr[2] - fr[0], fr[3] - fr[1]
        if ww < 4 or wh < 4 or fw < 4 or fh < 4 or not self._ensure_buffer(ww, wh):
            self.hide()
            return
        if not user32.PrintWindow(self.target, self._dc, PW_RENDERFULLCONTENT):
            # A single failed copy (the app is busy redrawing) shouldn't flash the blur at the
            # user: keep the last frame up briefly. It is still hidden from capture.
            now = time.perf_counter()
            if self._fail_since is None:
                self._fail_since = now
            if now - self._fail_since > FAIL_GRACE:
                self.hide()
            return
        self._fail_since = None
        dst = wt.POINT(fr[0], fr[1])
        size = wt.SIZE(fw, fh)
        src = wt.POINT(fr[0] - wr[0], fr[1] - wr[1])   # skip the invisible resize borders
        blend = BLENDFUNCTION(0, 0, 255, 0)              # fully opaque, no per-pixel alpha
        if user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(dst), ctypes.byref(size), self._dc,
                                      ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA):
            self.ready = True
        else:
            self.hide()

    def destroy(self):
        self._free_buffer()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None


class LiveCopyManager:
    """Runs the live-copy windows on their own thread. Thread-safe API for the Tk thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._wanted = set()
        self._copies = {}           # target hwnd -> _Copy (owned by the worker thread)
        self._info = {}             # target hwnd -> (copy hwnd, ready) snapshot for the Tk thread
        self.supported = None       # None = not known yet, False = Windows refused exclusion
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-copy", daemon=True)
        self._thread.start()

    # ---- called from the Tk thread
    def set_targets(self, targets):
        with self._lock:
            self._wanted = set(targets)

    def copy_hwnds(self):
        with self._lock:
            return {h for h, _ in self._info.values()}

    def place(self, target, insert_after):
        """Put target's copy right below `insert_after` in the stacking order, i.e. above the
        blur panel(s) that were just placed there - and show it once it has a frame.
        Async, so a busy worker thread never blocks the Tk thread."""
        with self._lock:
            info = self._info.get(target)
        if not info:
            return False
        hwnd, ready = info
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
        if ready:
            flags |= SWP_SHOWWINDOW
        user32.SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, flags)
        return ready

    def copy_for(self, target):
        """(copy hwnd, ready) for target, or None if it has no copy yet."""
        with self._lock:
            return self._info.get(target)

    def is_showing(self, target):
        with self._lock:
            info = self._info.get(target)
        return bool(info and info[1])

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)

    # ---- worker thread
    def _run(self):
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
        wc = WNDCLASSW(0, self._wndproc, 0, 0, hinst, None, None, None, None, CLASS_NAME)
        user32.RegisterClassW(ctypes.byref(wc))   # fails harmlessly if already registered
        msg = wt.MSG()
        try:
            while not self._stop.is_set():
                start = time.perf_counter()
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                with self._lock:
                    wanted = set(self._wanted)
                for target in list(self._copies):
                    if target not in wanted or not user32.IsWindow(target):
                        self._copies.pop(target).destroy()
                if self.supported is not False:
                    for target in wanted - set(self._copies):
                        copy = _Copy(target, hinst)
                        if not copy.excluded:
                            copy.destroy()
                            self.supported = False   # never show a copy Windows won't hide
                            break
                        self.supported = True
                        self._copies[target] = copy
                for copy in self._copies.values():
                    copy.render()
                with self._lock:
                    self._info = {t: (c.hwnd, c.ready) for t, c in self._copies.items()}
                time.sleep(max(0.0, 1.0 / FPS - (time.perf_counter() - start)))
        finally:
            for copy in self._copies.values():
                copy.destroy()
            self._copies.clear()
            with self._lock:
                self._info = {}
