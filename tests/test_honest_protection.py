"""The app must never say "protected" when it isn't, and never let a hidden window out."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import app  # noqa: E402
import mirror  # noqa: E402
import snip  # noqa: E402


def make_shield(**cfg):
    s = app.Shield.__new__(app.Shield)
    s.cfg = {**json.loads(json.dumps(app.DEFAULTS)), **cfg}
    s._muted_notifications = {}
    s.closing = s.paused = s.problem = s._peek_held = s._peek_seen = s._snipping = False
    s._missing_since = s.covers = s.reveal_rect = s.tray = s.update_state = None
    s.covered = s.live_showing = 0
    s._keys_down, s.skip = set(), set()
    s.show_toast = mock.Mock()
    s._apply_notification_mute = mock.Mock()
    return s


class SettingsFolder(unittest.TestCase):
    """Settings in a temporary folder, never the real ones."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "settings.json")
        for name, value in (("APP_DIR", self.dir.name), ("SETTINGS_PATH", self.path)):
            p = mock.patch.object(app, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def write(self, text, path=None):
        with open(path or self.path, "w", encoding="utf-8") as f:
            f.write(text)


class SharingModeTests(SettingsFolder):
    def test_f9_with_the_shield_off_warns_and_changes_nothing(self):
        s = make_shield(enabled=False)
        s.toggle_sharing_mode()
        self.assertFalse(s.cfg["sharing_mode"])
        text, color = s.show_toast.call_args.args[:2]
        self.assertIn("NOT protected", text)
        self.assertEqual(color, app.RED)

    def test_f9_with_the_shield_on(self):
        s = make_shield()
        s.toggle_sharing_mode()
        self.assertTrue(s.protecting())
        self.assertIn("ON", s.show_toast.call_args.args[0])
        s.toggle_sharing_mode()
        self.assertFalse(s.protecting())

    def test_tray_never_says_on_when_nothing_is_hidden(self):
        self.assertEqual(make_shield(enabled=False, sharing_mode=True).tray_state(), "shield switched off")
        self.assertEqual(make_shield(sharing_mode=True).tray_state(), "Sharing Mode ON")
        s = make_shield(sharing_mode=True)
        s.problem = True
        self.assertIn("NOT", s.tray_state())

    def test_update_waits_until_sharing_mode_is_off(self):
        self.assertFalse(make_shield(sharing_mode=True).can_install_update())
        self.assertTrue(make_shield(sharing_mode=False).can_install_update())


class UpdateNoticeTests(unittest.TestCase):
    def shield(self, **cfg):
        s = make_shield(**cfg)
        s._announced, s._checking_update = None, False
        s.update_info = ("v9.9.9", "url", None)
        return s

    def test_told_once_per_release(self):
        s = self.shield()
        s.announce_update()
        s.announce_update()
        self.assertEqual(s.show_toast.call_count, 1)
        self.assertIn("v9.9.9", s.show_toast.call_args.args[0])
        s.update_info = ("v9.9.10", "url", None)
        s.announce_update()
        self.assertEqual(s.show_toast.call_count, 2)

    def test_waits_until_sharing_mode_is_off(self):
        s = self.shield(sharing_mode=True)
        s.announce_update()
        s.show_toast.assert_not_called()
        s.cfg["sharing_mode"] = False
        s.announce_update()
        s.show_toast.assert_called_once()

    def test_silent_without_news_or_when_the_user_already_knows(self):
        for name, value in (("update_info", None), ("_checking_update", True), ("update_state", ("downloading", 0)),
                            ("_snipping", True), ("_announced", "v9.9.9")):
            s = self.shield()
            setattr(s, name, value)
            s.announce_update()
            s.show_toast.assert_not_called()

    def test_manual_check_does_not_repeat_the_message(self):
        s = self.shield()
        s.root = mock.Mock()
        s._update_checked(s.update_info)
        s.announce_update()
        s.show_toast.assert_called_once()

    def test_looks_every_hour(self):
        self.assertEqual(app.UPDATE_RECHECK, 3600)


class TickTests(unittest.TestCase):
    def run_tick(self, s, windows, covered):
        s.covers = mock.Mock()
        s.covers.alive.return_value = True
        s.covers.covered.return_value = frozenset(covered)
        s.covers.copies_showing.return_value = 0
        with mock.patch.object(app, "list_windows", return_value=windows):
            s.tick()
        return s.covers.cover.call_args.args

    def test_counts_only_windows_that_are_really_covered(self):
        s = make_shield(sharing_mode=True)
        wins = [(1, "WhatsApp", "WhatsApp.exe", False), (2, "WhatsApp", "WhatsApp.exe", False)]
        self.run_tick(s, wins, covered=[1])
        self.assertEqual(s.covered, 1)

    def test_minimized_private_window_is_ready_but_not_counted(self):
        s = make_shield(sharing_mode=True)
        args = self.run_tick(s, [(1, "WhatsApp", "WhatsApp.exe", True)], covered=[])
        self.assertEqual(args[0], {1})
        self.assertEqual(s.covered, 0)
        self.assertIsNone(s._missing_since)

    def test_public_browser_tabs_are_watched(self):
        s = make_shield(sharing_mode=True)
        args = self.run_tick(s, [(1, "News", "chrome.exe", False), (2, "Notes", "notepad.exe", False)], [])
        self.assertEqual(args[0], set())
        self.assertEqual(args[3], {1: ("News", "chrome.exe")})

    def test_dead_worker_is_replaced(self):
        s = make_shield(sharing_mode=True)
        s.covers = old = mock.Mock()
        old.alive.return_value = False
        with mock.patch.object(mirror, "Covers") as new, mock.patch.object(app, "list_windows", return_value=[]):
            new.return_value.covered.return_value = frozenset()
            s.tick()
        self.assertIs(s.covers, new.return_value)

    def test_alarm_only_when_the_gap_stays(self):
        s = make_shield(sharing_mode=True)
        s._report_missing(True, now=10.0)
        self.assertFalse(s.problem)
        s._report_missing(True, now=10.1 + app.PROBLEM_AFTER)
        self.assertTrue(s.problem)
        self.assertIn("NOT fully protected", s.show_toast.call_args.args[0])
        s._report_missing(True, now=20.0)
        self.assertEqual(s.show_toast.call_count, 1)
        s._report_missing(False)
        self.assertFalse(s.problem)

    def test_failing_tick_raises_the_alarm(self):
        s = make_shield(sharing_mode=True)
        s.covered = 3
        s.tick = mock.Mock(side_effect=RuntimeError("boom"))
        s.safe_tick()
        s._missing_since -= app.PROBLEM_AFTER + 0.1
        s.safe_tick()
        self.assertTrue(s.problem)
        self.assertEqual(s.covered, 0)

    def test_failing_tick_with_sharing_mode_off_is_no_alarm(self):
        s = make_shield()
        s.tick = mock.Mock(side_effect=RuntimeError("boom"))
        s.safe_tick()
        self.assertIsNone(s._missing_since)


class KeyTests(unittest.TestCase):
    def snip_key(self, s, vk, down):
        with mock.patch.object(app, "_key_down", side_effect=lambda k: k in down):
            return s._is_snip_key(vk)

    def test_win_key_stuck_after_locking_the_pc(self):
        s = make_shield(sharing_mode=True)
        s._keys_down = {app.VK_LWIN}                       # its key-up happened on the lock screen
        self.assertFalse(self.snip_key(s, app.VK_S, {app.VK_SHIFT}))

    def test_win_shift_s_and_print_screen(self):
        s = make_shield(sharing_mode=True)
        self.assertTrue(self.snip_key(s, app.VK_S, {app.VK_LWIN, app.VK_SHIFT}))
        self.assertTrue(self.snip_key(s, app.VK_S, {app.VK_RWIN, app.VK_SHIFT}))
        self.assertTrue(self.snip_key(s, app.VK_SNAPSHOT, set()))
        self.assertFalse(self.snip_key(s, app.VK_S, {app.VK_LWIN}))
        self.assertFalse(self.snip_key(make_shield(), app.VK_SNAPSHOT, set()))

    def test_peek_ends_when_the_key_up_was_lost(self):
        s = make_shield(sharing_mode=True)
        s._set_peek(True)
        with mock.patch.object(app, "_key_down", return_value=True):
            s._check_peek_key()
            self.assertTrue(s.paused)
        with mock.patch.object(app, "_key_down", return_value=False):
            s._check_peek_key()
        self.assertFalse(s.paused)

    def test_peek_from_the_button_stays(self):
        s = make_shield(sharing_mode=True)
        s.toggle_peek()
        with mock.patch.object(app, "_key_down", return_value=False):
            s._check_peek_key()
        self.assertTrue(s.paused)


class HookThreadTests(unittest.TestCase):
    def test_hotkeys_are_heard_while_the_main_thread_is_busy(self):
        s = make_shield()
        s._pending, s._hook_thread, s.hook_ok = app.queue.SimpleQueue(), None, False
        s.install_hotkeys()
        self.addCleanup(s.remove_hotkeys)
        self.assertTrue(s.hook_ok)
        heard = []
        s._keys_down = type("Keys", (set,), {"add": lambda _s, vk: heard.append(("down", vk)),
                                             "discard": lambda _s, vk: heard.append(("up", vk))})()
        app._tap_mask_key()                 # an unassigned key that does nothing in any program
        time.sleep(0.4)                     # this thread handles no messages, as during a screenshot
        self.assertIn(("down", app.VK_MASK), heard)
        self.assertIn(("up", app.VK_MASK), heard)
        self.assertTrue(s._pending.empty())  # software key presses never trigger anything
        s.remove_hotkeys()
        self.assertFalse(s.hook_ok)


class ProgramNameTests(unittest.TestCase):
    def setUp(self):
        app._exe_cache.clear()
        self.addCleanup(app._exe_cache.clear)

    def name(self, hwnd, process):
        def pid_of(_h, ref):
            ref._obj.value = 42                            # always the same process id
        with mock.patch.object(app.user32, "GetWindowThreadProcessId", side_effect=pid_of), \
                mock.patch("psutil.Process", side_effect=process):
            return app._exe_name(hwnd)

    def test_reused_process_id(self):
        self.assertEqual(self.name(1, lambda p: mock.Mock(**{"name.return_value": "notepad.exe"})), "notepad.exe")
        self.assertEqual(self.name(2, lambda p: mock.Mock(**{"name.return_value": "WhatsApp.exe"})), "WhatsApp.exe")

    def test_unknown_program_is_asked_again(self):
        self.assertEqual(self.name(1, RuntimeError), "")
        with mock.patch.object(app.time, "monotonic", return_value=time.monotonic() + 5):
            self.assertEqual(self.name(1, lambda p: mock.Mock(**{"name.return_value": "WhatsApp.exe"})),
                             "WhatsApp.exe")

    def test_closed_windows_are_forgotten(self):
        app._exe_cache[(-5, 42)] = ("WhatsApp.exe", None)
        app.list_windows(set())
        self.assertNotIn((-5, 42), app._exe_cache)


class SettingsTests(SettingsFolder):
    def test_round_trip(self):
        cfg = app.load_settings()
        cfg["private_processes"] = ["Slack.exe"]
        app.save_settings(cfg)
        again = app.load_settings()
        self.assertEqual(again["private_processes"], ["Slack.exe"])
        self.assertNotIn("settings_problem", again)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["settings.json", "settings.json.bak"])

    def test_first_start_is_no_problem(self):
        self.assertNotIn("settings_problem", app.load_settings())

    def test_live_copy_is_on_for_new_users(self):
        self.assertIs(app.load_settings()["capture_exclude"], True)

    def test_live_copy_keeps_the_choice_of_existing_users(self):
        for choice in (True, False):
            app.save_settings({**app.load_settings(), "capture_exclude": choice})
            self.assertIs(app.load_settings()["capture_exclude"], choice)

    def test_damaged_file_uses_the_backup(self):
        cfg = app.load_settings()
        cfg.update(private_processes=["Slack.exe"], sharing_mode=True, muted_notifications={"A": 1})
        app.save_settings(cfg)
        self.write('{"presets": ["Wha')
        again = app.load_settings()
        self.assertEqual(again["private_processes"], ["Slack.exe"])
        self.assertTrue(again["sharing_mode"])
        self.assertEqual(again["muted_notifications"], {"A": 1})
        self.assertTrue(again["settings_problem"])

    def test_both_files_damaged(self):
        for text in ("", "[]", "null", "{"):
            self.write(text)
            self.write(text, self.path + ".bak")
            cfg = app.load_settings()
            self.assertIn("WhatsApp", cfg["presets"])
            self.assertTrue(cfg["settings_problem"])

    def test_wrong_kinds_of_values_never_stop_the_hiding(self):
        self.write(json.dumps({"off": None, "presets": "x", "enabled": "no", "browser_processes": [1, "chrome.exe"],
                               "muted_notifications": [], "private_processes": ["Slack.exe"]}))
        cfg = app.load_settings()
        self.assertTrue(app.is_private(cfg, "WhatsApp", "WhatsApp.exe"))
        self.assertTrue(app.is_private(cfg, "x", "slack.exe"))
        self.assertIs(cfg["enabled"], True)
        self.assertEqual(cfg["browser_processes"], ["chrome.exe"])
        self.assertTrue(cfg["settings_problem"])

    def test_failed_write_keeps_the_old_file(self):
        app.save_settings({"private_processes": ["Slack.exe"]})
        with mock.patch.object(app.os, "replace", side_effect=OSError("disk full")):
            app.save_settings({"private_processes": []})
        self.assertEqual(app.load_settings()["private_processes"], ["Slack.exe"])


class UninstallTests(SettingsFolder):
    def test_notifications_come_back(self):
        app.save_settings({"sharing_mode": True, "muted_notifications": {"A": 1, "B": 0}})
        with mock.patch.object(app, "set_app_notifications") as put:
            app.restore_notifications()
        put.assert_has_calls([mock.call("A", enabled=True), mock.call("B", enabled=False)])
        self.assertEqual(app.load_settings()["muted_notifications"], {})

    def run_remove(self, extra):
        d = os.path.join(self.dir.name, "My Apps & Tools")
        os.makedirs(os.path.join(d, "_internal", "x"))
        exe = os.path.join(d, "HusnexaShareShield.exe")
        for f in [exe] + ([os.path.join(d, "keep.txt")] if extra else []):
            open(f, "w").close()
        subprocess.run(app.remove_files_command(exe), shell=True, capture_output=True, timeout=30,
                       cwd=os.environ.get("SystemRoot"))
        return d

    def test_removes_the_app_and_its_empty_folder(self):
        self.assertFalse(os.path.exists(self.run_remove(extra=False)))

    def test_leaves_other_files_in_the_folder(self):
        self.assertEqual(os.listdir(self.run_remove(extra=True)), ["keep.txt"])


class ScreenshotTests(unittest.TestCase):
    def snip(self, box, tool=None, copied=True):
        s = make_shield(sharing_mode=True)
        s.root = None
        with mock.patch.object(app, "list_windows", return_value=[(1, "WhatsApp", "WhatsApp.exe", False)]), \
                mock.patch.object(snip, "visible_rects", return_value=[(100, 100, 300, 300)]), \
                mock.patch.object(snip, "grab", return_value=("shot", (0, 0))), \
                mock.patch.object(snip, "remote_tool_running", return_value=tool), \
                mock.patch.object(snip, "to_clipboard", return_value=copied) as copy, \
                mock.patch.object(snip, "save") as save, \
                mock.patch.object(snip, "open_overlay",
                                  side_effect=lambda root, shot, origin, done: done("img", box)):
            s.start_snip()
        save.assert_called_once()
        self.assertFalse(s._snipping)
        return copy, s.show_toast.call_args.args[0]

    def test_private_picture_is_not_copied_while_anydesk_runs(self):
        for box in (None, (0, 0, 150, 150)):
            copy, text = self.snip(box, tool="AnyDesk")
            copy.assert_not_called()
            self.assertIn("Not copied: AnyDesk", text)

    def test_other_pictures_are_copied_as_usual(self):
        copy, text = self.snip((400, 400, 500, 500), tool="AnyDesk")
        copy.assert_called_once_with("img", stay_here=False)
        self.assertIn("copied", text)

    def test_private_picture_without_a_remote_tool_stays_on_this_pc(self):
        copy, _ = self.snip(None)
        copy.assert_called_once_with("img", stay_here=True)

    def test_failed_copy_is_not_called_copied(self):
        _, text = self.snip(None, copied=False)
        self.assertIn("couldn't copy", text)

    def test_overlap_uses_the_screen_position(self):
        rects = [(-500, 0, -300, 200)]                     # a monitor left of the main one
        self.assertTrue(snip.overlaps((50, 50, 100, 100), (-450, 0), rects))
        self.assertFalse(snip.overlaps((50, 50, 100, 100), (0, 0), rects))
        self.assertFalse(snip.overlaps(None, (0, 0), []))

    def test_remote_tools(self):
        self.assertEqual(snip.remote_tool_running(["explorer.exe", "AnyDesk.exe"]), "AnyDesk")
        self.assertEqual(snip.remote_tool_running(["TeamViewer_Service.exe"]), "TeamViewer")
        self.assertIsNone(snip.remote_tool_running(["explorer.exe", None, "chrome.exe"]))
        with mock.patch("psutil.process_iter", side_effect=RuntimeError):
            self.assertTrue(snip.remote_tool_running())


class SubtractRectTests(unittest.TestCase):
    def test_covers_everything_but_the_hole(self):
        full = (10, 10, 100, 80)
        for hole in (None, (0, 0, 5, 5), (30, 30, 20, 20), (0, 0, 60, 60), (0, 0, 500, 500), (50, 0, 20, 200)):
            rects = mirror.subtract_rect(full, hole)
            for x in range(10, 110, 5):
                for y in range(10, 90, 5):
                    hits = sum(rx <= x < rx + rw and ry <= y < ry + rh for rx, ry, rw, rh in rects)
                    in_hole = hole is not None and hole[0] <= x < hole[0] + hole[2] and hole[1] <= y < hole[1] + hole[3]
                    self.assertEqual(hits, 0 if in_hole else 1, (hole, x, y))


DUMMY = r"""
import sys, tkinter as tk
r = tk.Tk(); r.title("dummy"); r.geometry("300x200+40+40"); r.update()
print(int(r.wm_frame(), 16), flush=True)
def poll():
    r.after(30, poll)
import threading
def read():
    for line in sys.stdin:
        r.after(0, lambda c=line.strip(): exec(c, {"r": r}))
    r.after(0, r.destroy)
threading.Thread(target=read, daemon=True).start()
poll(); r.mainloop()
"""


class RealWindowTests(unittest.TestCase):
    """Real covers over a small window of another program (a dummy, nothing is captured)."""

    def setUp(self):
        self.p = subprocess.Popen([sys.executable, "-c", DUMMY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True)
        self.hwnd = int(self.p.stdout.readline())
        self.covers = mirror.Covers(lambda title, exe: "private" in title)

    def tearDown(self):
        self.covers.stop()
        self.p.stdin.close()
        self.p.wait(10)
        self.p.stdout.close()

    def tell(self, code):
        self.p.stdin.write(code + "\n")
        self.p.stdin.flush()

    def until(self, cond, what):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.01)
        self.fail(what)

    def panel(self):
        c = self.covers._covers.get(self.hwnd)
        return mirror._window_rect(c.panels[0]) if c and c.panels else None

    def test_follows_the_window_without_new_orders(self):
        self.covers.cover({self.hwnd}, True)
        self.until(lambda: self.hwnd in self.covers.covered(), "never covered")
        self.tell("r.geometry('360x240+200+150')")
        self.until(lambda: mirror._window_rect(self.hwnd)[0] >= 190
                   and self.panel() == mirror._frame_rect(self.hwnd), "panel did not follow")

    def test_tab_that_turns_private_is_covered_by_the_worker(self):
        self.covers.cover((), True, None, {self.hwnd: ("dummy", "chrome.exe")})
        time.sleep(0.2)
        self.assertNotIn(self.hwnd, self.covers.covered())
        self.tell("r.title('private chat')")
        self.until(lambda: self.hwnd in self.covers.covered(), "not covered after the title changed")

    def test_minimize_and_restore(self):
        self.covers.cover({self.hwnd}, True)
        self.until(lambda: self.hwnd in self.covers.covered(), "never covered")
        self.tell("r.iconify()")
        self.until(lambda: mirror.user32.IsIconic(self.hwnd) and not self.covers._covers[self.hwnd].shown, "not hidden")
        self.tell("r.deiconify()")
        self.until(lambda: self.covers._covers[self.hwnd].shown
                   and self.panel() == mirror._frame_rect(self.hwnd), "not covered after restore")

    def test_panel_that_cant_be_made_is_reported(self):
        with mock.patch.object(mirror, "_new_window", return_value=None):
            self.covers.cover({self.hwnd}, True)
            time.sleep(0.3)
            self.assertNotIn(self.hwnd, self.covers.covered())
        self.assertTrue(self.covers.alive())
        self.until(lambda: self.hwnd in self.covers.covered() and self.covers.copies_showing() == 1,
                   "panel and live copy did not come back")

    def test_copy_windows_wont_hide_is_never_shown(self):
        with mock.patch.object(mirror.user32, "SetWindowDisplayAffinity", return_value=0):
            self.covers.cover({self.hwnd}, True)
            self.until(lambda: self.hwnd in self.covers.covered(), "never covered")
            time.sleep(0.1)
        self.assertEqual(self.covers.copies_showing(), 0)
        self.assertIs(self.covers.supported, False)

    def test_error_or_dead_worker_is_reported_and_a_new_one_works(self):
        self.covers.cover({self.hwnd}, True)
        self.until(lambda: self.hwnd in self.covers.covered(), "never covered")
        with mock.patch.object(mirror._Cover, "show", side_effect=RuntimeError("boom")):
            time.sleep(0.2)
        self.assertTrue(self.covers.alive())
        self.covers.stop()
        self.assertFalse(self.covers.alive())
        self.assertEqual(self.covers.covered(), frozenset())
        self.covers = mirror.Covers()
        self.covers.cover({self.hwnd}, True)
        self.until(lambda: self.hwnd in self.covers.covered(), "second worker did not cover")


if __name__ == "__main__":
    unittest.main()
