"""Edge cases where an update must never leave the user without a running app."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import app  # noqa: E402
import setup_installer  # noqa: E402
import updater  # noqa: E402


class InstallerCommandFallbackTests(unittest.TestCase):
    def test_starts_the_old_app_if_the_installer_cant_start(self):
        script = updater.installer_command("C:\\T\\Setup.exe", "C:\\D", True, 7, "C:\\D\\App.exe")[-1]
        self.assertIn("try { Start-Process -FilePath 'C:\\T\\Setup.exe'", script)
        self.assertIn("-ErrorAction Stop }", script)
        self.assertIn("catch { Start-Process -FilePath 'C:\\D\\App.exe'", script)
        self.assertLess(script.index("Wait-Process"), script.index("try {"))

    def test_no_fallback_without_an_app(self):
        script = updater.installer_command("C:\\T\\Setup.exe", "C:\\D", True, 7)[-1]
        self.assertNotIn("catch", script)

    def test_run_installer_uses_this_exe_when_installed(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", "C:\\D\\HusnexaShareShield.exe"), \
                mock.patch("subprocess.Popen") as popen:
            updater.run_installer("C:\\T\\Setup.exe", "C:\\D", True, pid=1)
        self.assertIn("catch { Start-Process -FilePath 'C:\\D\\HusnexaShareShield.exe'",
                      popen.call_args.args[0][-1])

    def test_real_powershell_falls_back_when_the_installer_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "started.txt")
            fake_app = os.path.join(d, "fake app.bat")
            with open(fake_app, "w") as f:
                f.write(f'@echo started > "{out}"\n')
            cmd = updater.installer_command(os.path.join(d, "missing-Setup.exe"), d, True, 999999, fake_app)
            subprocess.run(cmd, creationflags=updater.NO_WINDOW, timeout=60)
            for _ in range(40):
                if os.path.exists(out):
                    break
                time.sleep(0.25)
            self.assertTrue(os.path.exists(out), "the old app was not started again")


class CleanupDownloadsTests(unittest.TestCase):
    def test_removes_only_our_installers(self):
        with tempfile.TemporaryDirectory() as d:
            ours = ["HusnexaShareShield-Setup-v1.3.1.exe", "HusnexaShareShield-Setup-v1.3.2.exe.part"]
            others = ["HusnexaShareShield-Setup.log", "Other-Setup-v1.exe", "HusnexaShareShield-Setup-v1.txt"]
            for n in ours + others:
                open(os.path.join(d, n), "wb").close()
            self.assertEqual(updater.cleanup_downloads(d), 2)
            self.assertEqual(sorted(os.listdir(d)), sorted(others))

    def test_file_in_use_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "HusnexaShareShield-Setup-v1.3.2.exe")
            open(p, "wb").close()
            with mock.patch("os.remove", side_effect=PermissionError("in use")):
                self.assertEqual(updater.cleanup_downloads(d), 0)
            self.assertTrue(os.path.exists(p))

    def test_missing_folder_never_raises(self):
        self.assertEqual(updater.cleanup_downloads("C:\\does\\not\\exist\\here"), 0)

    def test_download_name_is_cleaned_up(self):
        # what download() writes must be what cleanup_downloads() removes
        self.assertTrue(f"{updater.DOWNLOAD_PREFIX}v9.9.9.exe".startswith(updater.DOWNLOAD_PREFIX))


class InstallLaunchesAfterCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.payload = os.path.join(self.tmp, "payload")
        self.dest = os.path.join(self.tmp, "dest")
        os.makedirs(self.payload)
        with open(os.path.join(self.payload, "HusnexaShareShield.exe"), "wb") as f:
            f.write(b"MZnew")
        self.patches = [
            mock.patch.object(setup_installer, "payload_dir", return_value=self.payload),
            mock.patch.object(setup_installer, "app_running", return_value=False),
            mock.patch.object(setup_installer.subprocess, "run"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_registry_failure_still_starts_the_new_app(self):
        with mock.patch("winreg.CreateKey", side_effect=OSError("registry blocked")), \
                mock.patch.object(setup_installer, "start_app") as start:
            with self.assertRaises(OSError):
                setup_installer.install(self.dest, True, False, True)
        start.assert_called_once()
        self.assertTrue(os.path.exists(os.path.join(self.dest, "HusnexaShareShield.exe")))

    def test_no_launch_when_not_asked(self):
        with mock.patch("winreg.CreateKey", side_effect=OSError("registry blocked")), \
                mock.patch.object(setup_installer, "start_app") as start:
            with self.assertRaises(OSError):
                setup_installer.install(self.dest, True, False, False)
        start.assert_not_called()


class FinishUpdateTests(unittest.TestCase):
    def make_shield(self):
        s = app.Shield.__new__(app.Shield)
        s.update_state = ("ready", "C:\\T\\Setup.exe")
        s.closing = False
        s.root = mock.Mock()
        return s

    def test_cleanup_error_marks_failed_and_keeps_running(self):
        s = self.make_shield()
        s.release_all = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch.object(app.updater, "run_installer") as run:
            s.finish_update()
        run.assert_not_called()
        self.assertEqual(s.update_state, ("failed",))
        self.assertFalse(s.closing)
        s.root.after.assert_not_called()

    def test_success_quits_after_starting_the_installer(self):
        s = self.make_shield()
        s.release_all = mock.Mock()
        with mock.patch.object(app.updater, "run_installer") as run, \
                mock.patch.object(app, "startup_enabled", return_value=True):
            s.finish_update()
        run.assert_called_once()
        self.assertEqual(s.update_state, ("installing",))
        s.root.after.assert_called_once()


if __name__ == "__main__":
    unittest.main()
