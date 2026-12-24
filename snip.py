"""Your own screenshots while Sharing Mode is on.

Windows treats a screenshot exactly like a screen share: the live copies are left out of it and
the "Private" panels are what it captures. So with Sharing Mode on, Win+Shift+S (and Print
Screen) would give the user a picture of grey panels.

This module takes the picture itself instead: it grabs the screen, then paints each hidden
window's own content (PrintWindow) over the places where its Private panel shows - so the
picture looks exactly like what the user sees. The snip overlay that shows it is excluded from
capture too, so a meeting or remote viewer never sees the hidden window, not even for a moment.
"""

import ctypes
import ctypes.wintypes as wt
import os
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")

user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.OpenClipboard.argtypes = [wt.HWND]
user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wt.UINT
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GdiFlush.argtypes = []
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]

PW_RENDERFULLCONTENT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
WDA_EXCLUDEFROMCAPTURE = 0x11
CF_DIB = 8
GMEM_MOVEABLE = 0x0002
PANEL_RGB = (0x2b, 0x30, 0x38)   # the Private panel's color (mirror.PANEL_BG)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


def _rect(hwnd, frame):
    r = wt.RECT()
    if frame and dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
                                              ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return r.left, r.top, r.right, r.bottom
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def window_image(hwnd):
    """The window's own picture (as the user sees it in the live copy), or None."""
    from PIL import Image
    wr = _rect(hwnd, False)
    if not wr:
        return None, None
    w, h = wr[2] - wr[0], wr[3] - wr[1]
    if w <= 0 or h <= 0:
        return None, None
    bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateDIBSection(sdc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
    img = None
    try:
        if bmp and bits.value:
            old = gdi32.SelectObject(mdc, bmp)
            ok = user32.PrintWindow(hwnd, mdc, PW_RENDERFULLCONTENT)
            gdi32.GdiFlush()
            if ok:
                raw = ctypes.string_at(bits.value, w * h * 4)
                img = Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", 0, 1).copy()
            gdi32.SelectObject(mdc, old)
    finally:
        if bmp:
            gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)
    return img, wr


def _panel_mask(crop):
    """White where the Private panel shows in this piece of the screen picture: its exact color,
    plus the "Private" label in the middle of it (holes inside the panel are filled)."""
    from PIL import Image, ImageChops, ImageFilter
    diff = ImageChops.difference(crop, Image.new("RGB", crop.size, PANEL_RGB))
    r, g, b = diff.split()
    exact = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v <= 2 else 0)
    # Fill the label: close the mask on a small copy (cheap), then pull its edge in by one small
    # pixel so the filled area never reaches past the panel onto a window lying over it.
    k = 8
    sw, sh = max(1, crop.width // k), max(1, crop.height // k)
    small = exact.resize((sw, sh), Image.BOX).point(lambda v: 255 if v >= 128 else 0)
    small = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))
    small = small.filter(ImageFilter.MinFilter(3))
    filled = small.resize(crop.size, Image.NEAREST)
    return ImageChops.lighter(exact, filled)


def grab(targets):
    """A picture of the whole screen (all monitors) as the user sees it - the hidden windows
    in `targets` included. Returns (image, (left, top) of the virtual screen)."""
    from PIL import ImageGrab
    shot = ImageGrab.grab(all_screens=True)
    ox = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    oy = user32.GetSystemMetrics(77)
    for hwnd in targets:
        try:
            img, wr = window_image(hwnd)
            fr = _rect(hwnd, True)
            if img is None or not fr:
                continue
            # the visible frame, in picture coordinates, kept inside the picture
            l, t = max(fr[0] - ox, 0), max(fr[1] - oy, 0)
            r, b = min(fr[2] - ox, shot.width), min(fr[3] - oy, shot.height)
            if r - l < 4 or b - t < 4:
                continue
            area = (l, t, r, b)
            mask = _panel_mask(shot.crop(area))
            own = img.crop((l + ox - wr[0], t + oy - wr[1], r + ox - wr[0], b + oy - wr[1]))
            shot.paste(own, area, mask)
        except Exception:
            continue
    return shot, (ox, oy)


def visible_rects(targets):
    """Where these windows are on screen now: [(left, top, right, bottom)]."""
    return [r for r in (_rect(h, True) for h in targets) if r]


def overlaps(box, origin, rects):
    """Does the picture part `box` (None = all of it) touch one of the screen `rects`?"""
    if box is None:
        return bool(rects)
    l, t, r, b = box[0] + origin[0], box[1] + origin[1], box[2] + origin[0], box[3] + origin[1]
    return any(l < x1 and r > x0 and t < y1 and b > y0 for x0, y0, x1, y1 in rects)


# Remote-control apps that share the clipboard with the other side: start of the program name.
REMOTE_TOOLS = (("anydesk", "AnyDesk"), ("rustdesk", "RustDesk"), ("fatimadesk", "FatimaDesk"),
                ("fatima desk", "FatimaDesk"), ("teamviewer", "TeamViewer"), ("hoptodesk", "HopToDesk"),
                ("ultraviewer", "UltraViewer"), ("supremo", "Supremo"), ("srserver", "Splashtop"),
                ("srmanager", "Splashtop"), ("parsecd", "Parsec"), ("remoting_host", "Chrome Remote Desktop"),
                ("rdpclip", "Remote Desktop"), ("quickassist", "Quick Assist"), ("msra", "Remote Assistance"),
                ("tvnserver", "TightVNC"), ("winvnc", "VNC"), ("vncserver", "VNC"), ("dwagent", "DWService"),
                ("awesun", "AweSun"), ("aweray", "AweSun"), ("screenconnect", "ScreenConnect"),
                ("zohoassist", "Zoho Assist"), ("getscreen", "Getscreen"))


def remote_tool_running(names=None):
    """The name of a running remote-control app, or None. If that can't be checked, assume one."""
    try:
        if names is None:
            import psutil
            names = [p.info["name"] for p in psutil.process_iter(["name"])]
        for n in names:
            for start, label in REMOTE_TOOLS:
                if (n or "").lower().startswith(start):
                    return label
        return None
    except Exception:
        return "a remote-control app"


def _global(data):
    """Memory the clipboard takes over, holding `data`; 0 if there is none."""
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if h:
        ctypes.memmove(kernel32.GlobalLock(h), data, len(data))
        kernel32.GlobalUnlock(h)
    return h


def to_clipboard(img, stay_here=False):
    """Puts the picture on the clipboard, like Win+Shift+S does. True if it is there.
    stay_here: Windows must not sync it to the user's other devices or keep it in its history."""
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]           # a DIB is a BMP file without its 14-byte file header
    h = _global(data)
    if not h:
        return False
    for _ in range(10):                  # another program may hold the clipboard for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        kernel32.GlobalFree(h)
        return False
    try:
        user32.EmptyClipboard()
        if stay_here:
            for name in ("CanUploadToCloudClipboard", "CanIncludeInClipboardHistory"):
                flag = _global(bytes(4))         # DWORD 0 = no
                if flag and not user32.SetClipboardData(user32.RegisterClipboardFormatW(name), flag):
                    kernel32.GlobalFree(flag)
        if not user32.SetClipboardData(CF_DIB, h):
            kernel32.GlobalFree(h)
            return False
    finally:
        user32.CloseClipboard()
    return True


class GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]


def screenshots_folder():
    """Windows' own Screenshots folder (Pictures\\Screenshots, wherever Pictures lives)."""
    try:
        g = GUID(0xb7bede81, 0xdf94, 0x4682, (ctypes.c_ubyte * 8)(0xa7, 0xd8, 0x57, 0xa5, 0x26, 0x20, 0xb8, 0x6f))
        p = ctypes.c_wchar_p()
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wt.DWORD, wt.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0x8000, None, ctypes.byref(p)) == 0:  # KF_FLAG_CREATE
            path = p.value
            ole32.CoTaskMemFree(p)
            return path
    except Exception:
        pass
    path = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
    os.makedirs(path, exist_ok=True)
    return path


def save(img):
    path = os.path.join(screenshots_folder(), time.strftime("Screenshot %Y-%m-%d %H%M%S.png"))
    img.save(path)
    return path


def open_overlay(root, shot, origin, done):
    """Full-screen snip overlay showing the picture, dimmed; drag a box (or click once for the
    whole screen, Esc to cancel). The overlay is excluded from capture, so a screen share never
    shows it. Calls done(image or None, (left, top, right, bottom) of it in `shot`)."""
    import tkinter as tk
    from PIL import Image, ImageTk
    ox, oy = origin
    W, H = shot.size
    dim = Image.blend(shot, Image.new("RGB", shot.size, (0, 0, 0)), 0.45)

    win = tk.Toplevel(root)
    win.withdraw()
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.geometry(f"{W}x{H}+{ox}+{oy}")
    win.update_idletasks()
    try:
        user32.SetWindowDisplayAffinity(int(win.wm_frame(), 16), WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass
    canvas = tk.Canvas(win, width=W, height=H, highlightthickness=0, cursor="crosshair", bg="black")
    canvas.pack(fill="both", expand=True)
    canvas._dim = ImageTk.PhotoImage(dim)
    canvas.create_image(0, 0, image=canvas._dim, anchor="nw")
    st = {"x0": None, "y0": None, "img": None, "box": None, "photo": None, "pending": None, "over": False}

    # the hint, on the monitor with the mouse
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hint = tk.Label(canvas, text="Drag to snip  ·  Click = whole screen  ·  Esc = cancel",
                    bg="#1d2026", fg="white", font=("Segoe UI", 10), padx=12, pady=6)
    hint.place(x=pt.x - ox, y=max(pt.y - oy - 300, 24), anchor="n")

    def finish(img, box=None):
        if st["over"]:
            return
        st["over"] = True
        try:
            win.destroy()
        except Exception:
            pass
        done(img, box)

    def redraw():
        st["pending"] = None
        x0, y0, x1, y1 = st["sel"]
        l, t, r, b = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        if st["img"] is not None:
            canvas.delete(st["img"])
            canvas.delete(st["box"])
            st["img"] = st["box"] = None
        if r - l >= 2 and b - t >= 2:
            st["photo"] = ImageTk.PhotoImage(shot.crop((l, t, r, b)))
            st["img"] = canvas.create_image(l, t, image=st["photo"], anchor="nw")
            st["box"] = canvas.create_rectangle(l, t, r, b, outline="#1a8cff", width=2)

    def on_down(e):
        hint.place_forget()
        st["x0"], st["y0"] = e.x, e.y
        st["sel"] = (e.x, e.y, e.x, e.y)

    def on_drag(e):
        if st["x0"] is None:
            return
        st["sel"] = (st["x0"], st["y0"], e.x, e.y)
        if st["pending"] is None:
            st["pending"] = win.after(15, redraw)

    def on_up(e):
        if st["x0"] is None:
            return
        x0, y0 = st["x0"], st["y0"]
        if abs(e.x - x0) < 6 and abs(e.y - y0) < 6:
            finish(shot)                  # a click: the whole screen
            return
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        box = (max(l, 0), max(t, 0), min(r, W), min(b, H))
        finish(shot.crop(box), box)

    canvas.bind("<ButtonPress-1>", on_down)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_up)
    canvas.bind("<ButtonPress-3>", lambda e: finish(None))
    win.bind("<Escape>", lambda e: finish(None))
    win.deiconify()
    win.lift()
    win.focus_force()
    return win
