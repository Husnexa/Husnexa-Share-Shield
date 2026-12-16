import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from unittest import mock  # noqa: E402

import updater  # noqa: E402

NEW = "https://github.com/Husnexa/Husnexa-Share-Shield/releases/download/v1.3.1/HusnexaShareShield-Setup.exe"
OLD = "https://github.com/Husnexa/HusnexaShareShield/releases/download/v1.3.1/HusnexaShareShield-Setup.exe"


def rel(*assets):
    return {"assets": list(assets)}


def asset(url, name="HusnexaShareShield-Setup.exe", size=1234):
    a = {"browser_download_url": url, "name": name}
    if size is not None:
        a["size"] = size
    return a


class InstallerAssetTests(unittest.TestCase):
    def test_new_name_accepted(self):
        self.assertEqual(updater.installer_asset(rel(asset(NEW))), (NEW, 1234))

    def test_new_name_with_repo_arg(self):
        self.assertEqual(updater.installer_asset(rel(asset(NEW)), "Husnexa/Husnexa-Share-Shield"), (NEW, 1234))

    def test_old_name_accepted(self):
        self.assertEqual(updater.installer_asset(rel(asset(OLD))), (OLD, 1234))

    def test_case_insensitive(self):
        url = NEW.replace("Husnexa/Husnexa-Share-Shield", "husnexa/husnexa-share-shield")
        self.assertEqual(updater.installer_asset(rel(asset(url))), (url, 1234))

    def test_repo_arg_used(self):
        url = "https://github.com/Someone/Fork/releases/download/v2/HusnexaShareShield-Setup.exe"
        self.assertIsNone(updater.installer_asset(rel(asset(url))))
        self.assertEqual(updater.installer_asset(rel(asset(url)), "Someone/Fork"), (url, 1234))

    def test_size_returned_as_int(self):
        self.assertEqual(updater.installer_asset(rel(asset(NEW, size="4096"))), (NEW, 4096))

    def test_other_repos_rejected(self):
        for url in (
            "https://github.com/Evil/HusnexaShareShield/releases/download/v1/HusnexaShareShield-Setup.exe",
            "https://github.com/Husnexa/Other/releases/download/v1/HusnexaShareShield-Setup.exe",
            "https://github.com/Husnexa/Husnexa-Share-Shield-evil/releases/download/v1/HusnexaShareShield-Setup.exe",
            "https://github.com/Husnexa/Husnexa-Share-Shield/archive/v1/HusnexaShareShield-Setup.exe",
        ):
            with self.subTest(url=url):
                self.assertIsNone(updater.installer_asset(rel(asset(url))))

    def test_other_hosts_rejected(self):
        path = "/Husnexa/Husnexa-Share-Shield/releases/download/v1.3.1/HusnexaShareShield-Setup.exe"
        for host in ("evil.com", "objects.githubusercontent.com", "github.com.evil.com",
                     "evil.github.com", "github.com:8443", "user@github.com"):
            with self.subTest(host=host):
                self.assertIsNone(updater.installer_asset(rel(asset(f"https://{host}{path}"))))

    def test_http_rejected(self):
        self.assertIsNone(updater.installer_asset(rel(asset(NEW.replace("https://", "http://")))))

    def test_missing_or_zero_size_rejected(self):
        self.assertIsNone(updater.installer_asset(rel(asset(NEW, size=None))))
        self.assertIsNone(updater.installer_asset(rel(asset(NEW, size=0))))

    def test_wrong_asset_name_rejected(self):
        for name in ("HusnexaShareShield.zip", "HusnexaShareShield-Portable.exe", "Setup.exe.txt", ""):
            with self.subTest(name=name):
                url = NEW.rsplit("/", 1)[0] + "/" + (name or "x")
                self.assertIsNone(updater.installer_asset(rel(asset(url, name=name))))

    def test_no_assets(self):
        self.assertIsNone(updater.installer_asset({}))
        self.assertIsNone(updater.installer_asset({"assets": []}))
        self.assertIsNone(updater.installer_asset({"assets": None}))

    def test_missing_url(self):
        self.assertIsNone(updater.installer_asset(rel({"name": "HusnexaShareShield-Setup.exe", "size": 5})))

    def test_picks_setup_among_several(self):
        base = NEW.rsplit("/", 1)[0]
        release = rel(
            asset(base + "/HusnexaShareShield.zip", name="HusnexaShareShield.zip", size=10),
            asset(base + "/HusnexaShareShield-Portable.exe", name="HusnexaShareShield-Portable.exe", size=20),
            asset(NEW, size=30),
            asset(base + "/checksums.txt", name="checksums.txt", size=40),
        )
        self.assertEqual(updater.installer_asset(release), (NEW, 30))

    def test_skips_bad_setup_and_finds_good_one(self):
        evil = "https://evil.com/Husnexa/Husnexa-Share-Shield/releases/download/v1/HusnexaShareShield-Setup.exe"
        self.assertEqual(updater.installer_asset(rel(asset(evil, size=1), asset(NEW, size=2))), (NEW, 2))

    def test_path_traversal_rejected(self):
        url = "https://github.com/Husnexa/Husnexa-Share-Shield/releases/download/../../Evil/x/HusnexaShareShield-Setup.exe"
        self.assertIsNone(updater.installer_asset(rel(asset(url))))

    def test_encoded_path_traversal_rejected(self):
        # a percent-encoded ".." ("%2e%2e") must be caught too
        url = "https://github.com/Husnexa/Husnexa-Share-Shield/releases/download/%2e%2e/%2e%2e/Evil/x/HusnexaShareShield-Setup.exe"
        self.assertIsNone(updater.installer_asset(rel(asset(url))))


class _Handler(BaseHTTPRequestHandler):
    routes = {}  # path -> (bytes body, declared content-length or None)

    def do_GET(self):
        if self.path not in self.routes:
            self.send_error(404)
            return
        body, declared = self.routes[self.path]
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body) if declared is None else declared))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, *args):
        pass


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch("tempfile.gettempdir", return_value=self.tmp.name)
        p.start()
        self.addCleanup(p.stop)
        # Keep any system proxy away from the local test server.
        e = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"})
        e.start()
        self.addCleanup(e.stop)
        _Handler.routes = {}
        self.progress = []

    def serve(self, path, body, declared=None):
        _Handler.routes[path] = (body, declared)
        return self.base + path

    def files(self):
        return sorted(os.listdir(self.tmp.name))

    def test_intact_file(self):
        body = b"MZ" + os.urandom(300 * 1024 - 2)
        url = self.serve("/ok.exe", body)
        path = updater.download(url, len(body), "v1.3.1", self.progress.append, "test-agent", chunk=16 * 1024)
        self.assertEqual(os.path.dirname(os.path.abspath(path)), os.path.abspath(self.tmp.name))
        self.assertEqual(os.path.basename(path), "HusnexaShareShield-Setup-v1.3.1.exe")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), body)
        self.assertGreater(len(self.progress), 5)
        self.assertEqual(self.progress, sorted(self.progress))
        self.assertEqual(self.progress[-1], 1.0)
        self.assertTrue(all(0 < p <= 1.0 for p in self.progress))
        self.assertEqual(self.files(), ["HusnexaShareShield-Setup-v1.3.1.exe"])

    def test_sends_user_agent(self):
        seen = {}
        orig = _Handler.do_GET

        def spy(handler):
            seen["ua"] = handler.headers.get("User-Agent")
            orig(handler)

        with mock.patch.object(_Handler, "do_GET", spy):
            body = b"MZ" + b"\0" * 100
            updater.download(self.serve("/ua.exe", body), len(body), "v1", self.progress.append, "HusnexaShareShield")
        self.assertEqual(seen["ua"], "HusnexaShareShield")

    def test_non_exe_rejected(self):
        body = b"PK" + os.urandom(50 * 1024)
        url = self.serve("/zip.exe", body)
        with self.assertRaises(ValueError):
            updater.download(url, len(body), "v1.3.1", self.progress.append, "t", chunk=8192)
        self.assertEqual(self.files(), [])

    def test_short_file_rejected(self):
        # Server sends a complete response that is smaller than the size the release declared.
        body = b"MZ" + os.urandom(10 * 1024)
        url = self.serve("/short.exe", body)
        with self.assertRaises(ValueError):
            updater.download(url, len(body) + 5000, "v1.3.1", self.progress.append, "t", chunk=4096)
        self.assertEqual(self.files(), [])

    def test_long_file_rejected(self):
        body = b"MZ" + os.urandom(10 * 1024)
        url = self.serve("/long.exe", body)
        with self.assertRaises(ValueError):
            updater.download(url, len(body) - 100, "v1.3.1", self.progress.append, "t", chunk=4096)
        self.assertEqual(self.files(), [])
        self.assertLessEqual(max(self.progress), 1.0)

    def test_truncated_connection_rejected(self):
        # Server promises more bytes (Content-Length) than it sends, then closes the connection.
        body = b"MZ" + os.urandom(10 * 1024)
        url = self.serve("/cut.exe", body, declared=len(body) + 5000)
        with self.assertRaises(Exception):
            updater.download(url, len(body) + 5000, "v1.3.1", self.progress.append, "t", chunk=4096)
        self.assertEqual(self.files(), [], "a broken download should not leave a .part file behind")

    def test_http_error_raises(self):
        with self.assertRaises(Exception):
            updater.download(self.base + "/missing.exe", 100, "v1", self.progress.append, "t")
        self.assertEqual(self.files(), [])

    def test_tag_sanitised(self):
        body = b"MZ" + b"x" * 1000
        url = self.serve("/tag.exe", body)
        path = updater.download(url, len(body), "v1.3.1/../x", self.progress.append, "t")
        self.assertEqual(os.path.dirname(os.path.abspath(path)), os.path.abspath(self.tmp.name))
        name = os.path.basename(path)
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertTrue(name.startswith("HusnexaShareShield-Setup-") and name.endswith(".exe"))
        self.assertEqual(self.files(), [name])

    def test_empty_tag(self):
        body = b"MZ" + b"x" * 10
        url = self.serve("/e.exe", body)
        path = updater.download(url, len(body), "///", self.progress.append, "t")
        self.assertEqual(os.path.basename(path), "HusnexaShareShield-Setup-new.exe")

    def test_existing_file_replaced(self):
        old = os.path.join(self.tmp.name, "HusnexaShareShield-Setup-v2.exe")
        with open(old, "wb") as f:
            f.write(b"stale")
        body = b"MZ" + b"y" * 500
        path = updater.download(self.serve("/r.exe", body), len(body), "v2", self.progress.append, "t")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), body)


class CanSelfUpdateTests(unittest.TestCase):
    def test_not_frozen(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            self.assertFalse(updater.can_self_update())
        if not hasattr(sys, "frozen"):
            self.assertFalse(updater.can_self_update())

    def test_frozen(self):
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertTrue(updater.can_self_update())


class RunInstallerTests(unittest.TestCase):
    path = os.path.join("C:\\", "Temp", "HusnexaShareShield-Setup-v1.3.1.exe")
    dest = os.path.join("C:\\", "Users", "x", "AppData", "Local", "Programs", "HusnexaShareShield")

    def run_it(self, keep, fail_powershell=False):
        effects = [OSError("no powershell"), None] if fail_powershell else None
        with mock.patch("subprocess.Popen", side_effect=effects) as popen:
            updater.run_installer(self.path, self.dest, keep, pid=4242)
        return popen

    def test_waits_for_the_app_then_starts_the_installer(self):
        popen = self.run_it(True)
        popen.assert_called_once()
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], "powershell")
        script = cmd[-1]
        self.assertIn("Wait-Process -Id 4242", script)
        self.assertLess(script.index("Wait-Process"), script.index("Start-Process"))
        self.assertIn(f"-FilePath '{self.path}'", script)
        self.assertIn(f'--silent --dir "{self.dest}" --no-shortcuts', script)
        self.assertNotIn("--no-startup", script)
        flags = popen.call_args.kwargs["creationflags"]
        self.assertEqual(flags & 0x08000000, 0x08000000)   # CREATE_NO_WINDOW
        self.assertEqual(flags & 0x00000200, 0x00000200)   # CREATE_NEW_PROCESS_GROUP

    def test_no_startup(self):
        script = self.run_it(False).call_args.args[0][-1]
        self.assertIn("--no-shortcuts --no-startup", script)

    def test_quotes_in_path_are_escaped(self):
        cmd = updater.installer_command("C:\\O'Brien\\Setup.exe", "C:\\d", True, 1)
        self.assertIn("-FilePath 'C:\\O''Brien\\Setup.exe'", cmd[-1])

    def test_default_pid_is_this_process(self):
        with mock.patch("subprocess.Popen") as popen:
            updater.run_installer(self.path, self.dest, True)
        self.assertIn(f"Wait-Process -Id {os.getpid()} ", popen.call_args.args[0][-1])

    def test_falls_back_to_running_the_installer_directly(self):
        popen = self.run_it(True, fail_powershell=True)
        self.assertEqual(popen.call_count, 2)
        call = popen.call_args
        self.assertEqual(call.args[0], [self.path, "--silent", "--dir", self.dest, "--no-shortcuts"])
        self.assertEqual(call.kwargs["creationflags"], updater.DETACHED)
        self.assertEqual(call.kwargs["cwd"], os.path.dirname(self.path))

    def test_fallback_no_startup(self):
        call = self.run_it(False, fail_powershell=True).call_args
        self.assertEqual(call.args[0], [self.path, "--silent", "--dir", self.dest, "--no-shortcuts", "--no-startup"])


if __name__ == "__main__":
    unittest.main()
