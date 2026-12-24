"""
Husnexa Share Shield Setup - installs the app (Start menu, shortcuts, start with Windows, uninstall entry).

Normal use: double-click.
Silent (testing / IT):  HusnexaShareShield-Setup.exe --silent [--dir PATH] [--no-startup] [--no-shortcuts] [--no-launch]
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

APP_NAME = "Husnexa Share Shield"
APP_ID = "HusnexaShareShield"
from version import VERSION  # noqa: E402 - same number as the app, shown under Installed apps
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000


def payload_dir():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "payload")


def desktop_dir():
    """The user's real Desktop folder. Asking Windows matters: when OneDrive backs up the
    Desktop it lives at ...\\OneDrive\\Desktop, not ~\\Desktop."""
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:  # CSIDL_DESKTOPDIRECTORY
        return buf.value
    return os.path.join(os.path.expanduser("~"), "Desktop")


def make_shortcut(path, target, workdir):
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def q(s):   # PowerShell single-quoted string: a ' inside (e.g. C:\\Users\\O'Brien) is written ''
        return s.replace("'", "''")

    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
          "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.IconLocation='%s,0';"
          "$s.Description='Husnexa Share Shield - keep your chats off the screen share';$s.Save()") % (
        q(path), q(target), q(workdir), q(target))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, creationflags=NO_WINDOW)


LOG_PATH = os.path.join(os.environ.get("TEMP", os.path.expanduser("~")), APP_ID + "-Setup.log")
log_on = False   # only silent installs (the in-app update) write the log


def log(msg):
    # never let logging break the install
    if not log_on:
        return
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def app_running():
    # True if any HusnexaShareShield.exe is running (the setup itself is HusnexaShareShield-Setup.exe)
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {APP_ID}.exe", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    except Exception:
        return False
    return f'"{APP_ID}.exe"'.lower() in out.lower()


def wait_for_exit(timeout=15.0, poll=0.25):
    # wait until the app has really gone; True if it did
    end = time.monotonic() + timeout
    while app_running():
        if time.monotonic() >= end:
            return False
        time.sleep(poll)
    return True


def copy_with_retries(src, dest, tries=10, delay=0.75, log=log):
    # Windows can keep files locked for a moment after a process ends, so try again a few times.
    # shutil.Error (copytree's collected errors) and PermissionError are both OSError.
    for attempt in range(1, tries + 1):
        try:
            shutil.copytree(src, dest, dirs_exist_ok=True)
            log(f"copied files (attempt {attempt})")
            return attempt
        except OSError as e:
            log(f"copy attempt {attempt} of {tries} failed: {e}")
            if attempt == tries:
                raise
            time.sleep(delay)


def start_app(exe, dest):
    subprocess.Popen([exe], cwd=dest, creationflags=0x00000008 | 0x00000200)   # detached


def install(dest, startup, shortcuts, launch):
    import winreg
    exe = os.path.join(dest, APP_ID + ".exe")
    log(f"install {VERSION} to {dest} (startup={startup}, shortcuts={shortcuts}, launch={launch})")
    # stop a running copy (needed for updates) and wait until it has really exited
    was_running = app_running()
    # taskkill runs even if tasklist saw nothing, in case tasklist itself failed
    subprocess.run(["taskkill", "/F", "/IM", APP_ID + ".exe"], capture_output=True, creationflags=NO_WINDOW)
    if was_running:
        log("app was running, stopped it")
        if not wait_for_exit(15):
            log("app still running after 15 s, trying the copy anyway")
        time.sleep(0.5)   # Windows can hold file handles briefly after exit
    try:
        copy_with_retries(payload_dir(), dest)
    except Exception as e:
        log(f"copy failed: {e}")
        # don't leave the user with no running app: start the old copy again
        if (was_running or launch) and os.path.exists(exe):
            try:
                start_app(exe, dest)
                log("started the old app again")
            except Exception as e2:
                log(f"could not start the old app: {e2}")
        raise

    # The files are in place now: whatever happens below, start the app if asked, so a
    # failed shortcut or registry write never leaves the user without it.
    try:
        if shortcuts:
            start_menu = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs", APP_NAME + ".lnk")
            make_shortcut(start_menu, exe, dest)
            make_shortcut(os.path.join(desktop_dir(), APP_NAME + ".lnk"), exe, dest)

        if startup:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, f'"{exe}" --background')

        size_kb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(dest) for f in fs) // 1024
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            for name, val in (("DisplayName", APP_NAME), ("DisplayVersion", VERSION), ("Publisher", "Husnexa"),
                              ("InstallLocation", dest), ("DisplayIcon", exe),
                              ("UninstallString", f'"{exe}" --uninstall')):
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        log("registry written")

    finally:
        if launch:
            try:
                start_app(exe, dest)
                log("app started")
            except Exception as e:
                log(f"could not start the app: {e}")
    return exe


def default_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP_ID)


def gui():
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title("Husnexa Share Shield Setup")
    root.geometry("460x340")
    root.configure(bg="#14161a")
    root.resizable(False, False)
    BG, FG = "#14161a", "#e6e9ef"
    tk.Label(root, text="Husnexa Share Shield", font=("Segoe UI", 22, "bold"), bg=BG, fg=FG).pack(pady=(18, 0))
    tk.Label(root, text="Keeps your personal chats off the screen when you share your screen.\n"
                        "Press F9 before you share. Viewers see a \"Private\" panel instead.",
             bg=BG, fg="#9aa3b2", font=("Segoe UI", 10)).pack(pady=(4, 14))
    v_start, v_short = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
    for text, var in (("Start automatically when Windows starts (recommended)", v_start),
                      ("Create Desktop and Start menu shortcuts", v_short)):
        tk.Checkbutton(root, text=text, variable=var, bg=BG, fg=FG, selectcolor=BG, activebackground=BG,
                       activeforeground=FG, font=("Segoe UI", 10)).pack(anchor="w", padx=40, pady=2)
    tk.Label(root, text=f"Install location: {default_dir()}", bg=BG, fg="#6b7380", font=("Segoe UI", 8)).pack(pady=(10, 0))
    status = tk.Label(root, text="", bg=BG, fg="#5bd48c", font=("Segoe UI", 10))
    status.pack(pady=4)

    def go():
        btn.config(state="disabled")
        status.config(text="Installing...")
        root.update()
        try:
            install(default_dir(), v_start.get(), v_short.get(), True)
        except Exception as e:
            messagebox.showerror("Husnexa Share Shield Setup", f"Installation failed:\n{e}")
            btn.config(state="normal")
            return
        messagebox.showinfo("Husnexa Share Shield Setup",
                            "Husnexa Share Shield is installed.\n\nLook for its icon in the system tray (near the clock). "
                            "Right-click it to control everything.")
        root.destroy()

    btn = tk.Button(root, text="Install", command=go, bg="#2b6cff", fg="white", relief="flat",
                    font=("Segoe UI", 11, "bold"), padx=28, pady=6)
    btn.pack(pady=8)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--dir")
    ap.add_argument("--no-startup", action="store_true")
    ap.add_argument("--no-shortcuts", action="store_true")
    ap.add_argument("--no-launch", action="store_true")
    a = ap.parse_args()
    if a.silent:
        global log_on
        log_on = True
        try:
            install(a.dir or default_dir(), not a.no_startup, not a.no_shortcuts, not a.no_launch)
        except Exception as e:
            log(f"install failed: {e!r}")
            sys.exit(1)
        log("install finished")
    else:
        gui()


if __name__ == "__main__":
    main()
