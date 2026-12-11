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

APP_NAME = "Husnexa Share Shield"
APP_ID = "HusnexaShareShield"
from version import VERSION  # noqa: E402 - same number as the app, shown under Installed apps
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000


def payload_dir():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "payload")


def make_shortcut(path, target, workdir):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
          "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.IconLocation='%s,0';"
          "$s.Description='Husnexa Share Shield - keep your chats off the screen share';$s.Save()") % (
        path, target, workdir, target)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, creationflags=NO_WINDOW)


def install(dest, startup, shortcuts, launch):
    import winreg
    exe = os.path.join(dest, APP_ID + ".exe")
    # stop a running copy (needed for updates)
    subprocess.run(["taskkill", "/F", "/IM", APP_ID + ".exe"], capture_output=True, creationflags=NO_WINDOW)
    shutil.copytree(payload_dir(), dest, dirs_exist_ok=True)

    if shortcuts:
        start_menu = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs", APP_NAME + ".lnk")
        make_shortcut(start_menu, exe, dest)
        make_shortcut(os.path.join(os.path.expanduser("~"), "Desktop", APP_NAME + ".lnk"), exe, dest)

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

    if launch:
        subprocess.Popen([exe], cwd=dest, creationflags=0x00000008 | 0x00000200)   # detached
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
                        "You see everything normally. The viewer does not.",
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
        install(a.dir or default_dir(), not a.no_startup, not a.no_shortcuts, not a.no_launch)
    else:
        gui()


if __name__ == "__main__":
    main()
