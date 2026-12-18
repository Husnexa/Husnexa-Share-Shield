"""Fixes from PRs #5, #6 and #8, brought onto the current code."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import app  # noqa: E402
import setup_installer  # noqa: E402

AUMID = "WhatsApp!App"


def shield_with(cfg):
    s = app.Shield.__new__(app.Shield)
    s.cfg = cfg
    s._muted_notifications = s.cfg.setdefault("muted_notifications", {})
    return s


class PersistMuteTests(unittest.TestCase):
    def setUp(self):
        self.registry = {AUMID: 1}          # the user's own choice: notifications on

        def fake_set(aumid, enabled):
            prev = self.registry.get(aumid)
            self.registry[aumid] = 1 if enabled else 0
            return prev
        self.patches = [mock.patch.object(app, "NOTIFICATION_AUMIDS", [AUMID]),
                        mock.patch.object(app, "set_app_notifications", side_effect=fake_set),
                        mock.patch.object(app, "save_settings")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_killed_while_muted_restores_the_users_setting_next_run(self):
        cfg = {"sharing_mode": True}
        shield_with(cfg)._apply_notification_mute(True)          # run 1 mutes, then is killed
        self.assertEqual(self.registry[AUMID], 0)
        self.assertEqual(cfg["muted_notifications"], {AUMID: 1})  # saved in settings
        s2 = shield_with(cfg)                                     # run 2 starts with the saved cfg
        s2._apply_notification_mute(True)                         # registry now says 0 (our mute)
        self.assertEqual(cfg["muted_notifications"], {AUMID: 1})  # the user's 1 is kept
        s2._apply_notification_mute(False)                        # Sharing Mode off
        self.assertEqual(self.registry[AUMID], 1)                 # notifications back on
        self.assertEqual(cfg["muted_notifications"], {})

    def test_mute_state_is_saved(self):
        cfg = {"sharing_mode": True}
        shield_with(cfg)._apply_notification_mute(True)
        app.save_settings.assert_called_with(cfg)


class TrayQueueTests(unittest.TestCase):
    def make(self):
        s = app.Shield.__new__(app.Shield)
        s._pending = app.queue.SimpleQueue()
        s.root = mock.Mock()
        for name in ("toggle_sharing_mode", "toggle_peek", "toggle_reveal_select", "start_update", "_set_peek"):
            setattr(s, name, mock.Mock())
        return s

    def test_empty_queue(self):
        self.assertFalse(self.make().run_pending_hotkey_actions())

    def test_actions_run_on_the_calling_thread_in_order(self):
        s = self.make()
        for a in ("sharing", "peek_toggle", "reveal", "show", "update"):
            s._pending.put(a)
        self.assertFalse(s.run_pending_hotkey_actions())
        s.toggle_sharing_mode.assert_called_once()
        s.toggle_peek.assert_called_once()
        s.toggle_reveal_select.assert_called_once()
        s.start_update.assert_called_once()
        s.root.deiconify.assert_called_once()
        s.root.lift.assert_called_once()

    def test_quit_destroys_and_stops(self):
        s = self.make()
        s._pending.put("quit")
        s._pending.put("sharing")
        self.assertTrue(s.run_pending_hotkey_actions())
        s.root.destroy.assert_called_once()
        s.toggle_sharing_mode.assert_not_called()

    def test_one_failing_action_does_not_stop_the_rest(self):
        s = self.make()
        s.toggle_sharing_mode.side_effect = RuntimeError("boom")
        s._pending.put("sharing")
        s._pending.put("reveal")
        s.run_pending_hotkey_actions()
        s.toggle_reveal_select.assert_called_once()


class ShortcutTests(unittest.TestCase):
    def test_desktop_dir_is_a_real_folder(self):
        self.assertTrue(os.path.isdir(setup_installer.desktop_dir()))

    def test_apostrophes_are_escaped(self):
        with mock.patch.object(setup_installer.subprocess, "run") as run, \
                mock.patch("os.makedirs"):
            setup_installer.make_shortcut("C:\\Users\\O'Brien\\Desktop\\x.lnk",
                                          "C:\\Users\\O'Brien\\App\\a.exe", "C:\\Users\\O'Brien\\App")
        ps = run.call_args.args[0][-1]
        self.assertIn("CreateShortcut('C:\\Users\\O''Brien\\Desktop\\x.lnk')", ps)
        self.assertIn("TargetPath='C:\\Users\\O''Brien\\App\\a.exe'", ps)
        self.assertNotIn("O'Brien", ps)


if __name__ == "__main__":
    unittest.main()
