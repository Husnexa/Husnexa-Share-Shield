"""
In-app update: download the new release's installer and run it silently.

The installer (setup_installer.py) already stops the running app, copies the new files over the
old ones and starts the new version, so the app only has to fetch it, check it and hand over.
Network work runs on a background thread; nothing here touches Tk.
"""
import os
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

# Only ever download an installer attached to one of this project's own GitHub releases. The
# repo was renamed from Husnexa/HusnexaShareShield; GitHub serves old links under the old name,
# so both are accepted, alongside whatever name the app is told to check.
KNOWN_REPOS = ("Husnexa/Husnexa-Share-Shield", "Husnexa/HusnexaShareShield")
INSTALLER_SUFFIX = "-Setup.exe"
DOWNLOAD_PREFIX = "HusnexaShareShield-Setup-"   # downloads are TEMP\HusnexaShareShield-Setup-<tag>.exe
NO_WINDOW, NEW_GROUP = 0x08000000, 0x00000200   # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP
DETACHED = 0x00000008 | NEW_GROUP              # DETACHED_PROCESS


def allowed_prefixes(repo=None):
    repos = ((repo,) if repo else ()) + KNOWN_REPOS
    return tuple(f"/{r}/releases/download/".lower() for r in repos)


def installer_asset(release, repo=None):
    """(download_url, size) of the release's Setup.exe, or None if it has no usable one. Only
    https links to github.com under this project's repo (repo, or a known old name) count."""
    prefixes = allowed_prefixes(repo)
    for a in release.get("assets") or []:
        url = a.get("browser_download_url") or ""
        u = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(u.path).lower()
        if (a.get("name", "").endswith(INSTALLER_SUFFIX) and u.scheme == "https" and u.netloc == "github.com"
                and path.startswith(prefixes) and ".." not in path and a.get("size")):
            return url, int(a["size"])
    return None


def can_self_update():
    """Only the installed .exe can replace itself; running from source just opens the page."""
    return bool(getattr(sys, "frozen", False))


def cleanup_downloads(folder=None):
    """Delete installers an earlier update left in TEMP (about 35 MB each). One still in use
    (the installer that just ran may not have exited yet) is skipped and goes next time.
    Returns how many files were removed. Never raises."""
    removed = 0
    try:
        folder = folder or tempfile.gettempdir()
        for name in os.listdir(folder):
            if name.startswith(DOWNLOAD_PREFIX) and name.endswith((".exe", ".exe.part")):
                try:
                    os.remove(os.path.join(folder, name))
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def download(url, size, tag, progress, user_agent, chunk=64 * 1024):
    """Download the installer to TEMP, calling progress(fraction) as it goes. Returns the file's
    path. Raises if the download fails, is the wrong size or isn't a Windows program."""
    safe_tag = "".join(c for c in tag if c.isalnum() or c in ".-_") or "new"
    dest = os.path.join(tempfile.gettempdir(), f"{DOWNLOAD_PREFIX}{safe_tag}.exe")
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    got = 0
    with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as f:
        while True:
            block = resp.read(chunk)
            if not block:
                break
            f.write(block)
            got += len(block)
            progress(min(got / size, 1.0))
    with open(part, "rb") as f:
        head = f.read(2)
    if got != size or head != b"MZ":
        os.remove(part)
        raise ValueError(f"downloaded file is not the installer ({got} of {size} bytes)")
    os.replace(part, dest)
    return dest


def _ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


def installer_command(path, install_dir, keep_startup, pid, app_exe=None):
    """A hidden PowerShell command that waits for this app (pid) to exit, then starts the
    installer. Installers up to v1.3.1 stop the app and copy straight away, before Windows has
    let go of its files, so the copy failed; starting them only once the app is gone avoids
    that whichever installer the new release ships. If the installer can't be started (an
    antivirus took it, it was deleted, policy blocks it), app_exe - the app that just quit - is
    started again, so the user isn't left without it."""
    args = f'--silent --dir "{install_dir}" --no-shortcuts' + ("" if keep_startup else " --no-startup")
    start = (f"Start-Process -FilePath {_ps_quote(path)} -ArgumentList {_ps_quote(args)} "
             f"-WorkingDirectory {_ps_quote(os.path.dirname(path))} -ErrorAction Stop")
    if app_exe:
        start = (f"try {{ {start} }} catch {{ Start-Process -FilePath {_ps_quote(app_exe)} "
                 f"-WorkingDirectory {_ps_quote(os.path.dirname(app_exe))} }}")
    script = (f"Wait-Process -Id {int(pid)} -Timeout 30 -ErrorAction SilentlyContinue; "
              "Start-Sleep -Milliseconds 700; " + start)
    return ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script]


def run_installer(path, install_dir, keep_startup, pid=None, app_exe=None):
    """Start the installer silently into the current install folder, once this app has exited
    (the caller quits right after this). It replaces the files and launches the new version.
    Existing shortcuts are left as they are, and the user's Start with Windows choice is kept.
    If PowerShell can't be started, the installer is run directly (it stops the app itself).
    app_exe defaults to this program when it is the installed .exe."""
    pid = os.getpid() if pid is None else pid
    if app_exe is None and can_self_update():
        app_exe = sys.executable
    try:
        subprocess.Popen(installer_command(path, install_dir, keep_startup, pid, app_exe),
                         creationflags=NO_WINDOW | NEW_GROUP, close_fds=True)
        return
    except OSError:
        pass
    args = [path, "--silent", "--dir", install_dir, "--no-shortcuts"]
    if not keep_startup:
        args.append("--no-startup")
    subprocess.Popen(args, cwd=os.path.dirname(path), creationflags=DETACHED, close_fds=True)
