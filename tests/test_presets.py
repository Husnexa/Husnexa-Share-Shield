"""The tick-box list of apps and sites, and moving old settings onto it."""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

OLD = {
    "enabled": True, "sharing_mode": True, "capture_exclude": True, "blur_strength": 150,
    "private_processes": ["WhatsApp.exe", "WhatsApp.Root.exe", "Telegram.exe", "Discord.exe",
                          "Signal.exe", "Messenger.exe", "Slack.exe"],
    "browser_processes": ["chrome.exe", "msedge.exe"],
    "private_title_keywords": ["WhatsApp", "Instagram", "Facebook", "Messenger", "Telegram",
                               "Discord", "Snapchat", "TikTok", "Gmail", "MyBank"],
}


class PresetTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            old, app.SETTINGS_PATH = app.SETTINGS_PATH, path
            try:
                return app.load_settings()
            finally:
                app.SETTINGS_PATH = old

    def test_old_settings_become_ticks_and_extras_stay(self):
        cfg = self.load(OLD)
        self.assertEqual(cfg["presets"], ["WhatsApp", "WhatsApp Beta", "WhatsApp Business", "Facebook", "Messenger", "Instagram", "TikTok",
                                          "Snapchat", "Telegram", "Discord", "Signal", "Gmail"])
        self.assertEqual(cfg["private_processes"], ["Slack.exe"])
        self.assertEqual(cfg["private_title_keywords"], ["MyBank"])

    def test_same_things_hidden_after_moving(self):
        cfg = self.load(OLD)
        for title, exe in [("WhatsApp", "WhatsApp.Root.exe"), ("x", "Slack.exe"),
                           ("Inbox - Gmail - Google Chrome", "chrome.exe"),
                           ("MyBank login", "msedge.exe")]:
            self.assertTrue(app.is_private(cfg, title, exe), (title, exe))
            self.assertTrue(app.is_private(OLD, title, exe), (title, exe))
        self.assertFalse(app.is_private(cfg, "YouTube - Google Chrome", "chrome.exe"))

    def test_untick_stops_hiding_app_and_tab(self):
        cfg = self.load(OLD)
        cfg["presets"].remove("WhatsApp")
        self.assertFalse(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))
        self.assertFalse(app.is_private(cfg, "WhatsApp Web - Google Chrome", "chrome.exe"))

    def test_tick_hides_new_site(self):
        cfg = copy.deepcopy(app.DEFAULTS)
        self.assertFalse(app.is_private(cfg, "Home / X - Google Chrome", "chrome.exe"))
        cfg["presets"].append("X (Twitter)")
        self.assertTrue(app.is_private(cfg, "Home / X - Google Chrome", "chrome.exe"))

    def test_saved_ticks_are_kept(self):
        data = dict(OLD, presets=["YouTube"], private_processes=[], private_title_keywords=[],
                    whatsapp_split=True)
        cfg = self.load(data)
        self.assertEqual(cfg["presets"], ["YouTube"])
        self.assertFalse(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))

    def test_own_entries_can_be_unticked(self):
        cfg = self.load(OLD)
        cfg["off"] = ["slack.exe", "MyBank"]
        self.assertFalse(app.is_private(cfg, "x", "Slack.exe"))
        self.assertFalse(app.is_private(cfg, "MyBank login", "msedge.exe"))
        cfg["off"] = []
        self.assertTrue(app.is_private(cfg, "x", "Slack.exe"))
        self.assertTrue(app.is_private(cfg, "MyBank login", "msedge.exe"))

    def test_whatsapp_and_business_ticked_apart(self):
        cfg = self.load({})
        for title, exe in [("WhatsApp", "WhatsApp.Root.exe"), ("WhatsApp Business", "WhatsApp.Root.exe"),
                           ("WhatsApp - Google Chrome", "chrome.exe"),
                           ("WhatsApp Business - Google Chrome", "chrome.exe")]:
            self.assertTrue(app.is_private(cfg, title, exe), title)
        cfg["presets"].remove("WhatsApp")
        self.assertFalse(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))
        self.assertFalse(app.is_private(cfg, "WhatsApp - Google Chrome", "chrome.exe"))
        self.assertTrue(app.is_private(cfg, "WhatsApp Business", "WhatsApp.Root.exe"))
        self.assertTrue(app.is_private(cfg, "WhatsApp Business - Google Chrome", "chrome.exe"))
        cfg["presets"] += ["WhatsApp"]
        cfg["presets"].remove("WhatsApp Business")
        self.assertTrue(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))
        self.assertFalse(app.is_private(cfg, "WhatsApp Business", "WhatsApp.Root.exe"))

    def test_beta_has_its_own_tick(self):
        cfg = self.load({})
        cfg["presets"] = ["WhatsApp"]
        self.assertTrue(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))
        self.assertFalse(app.is_private(cfg, "WhatsApp Beta", "WhatsApp.Root.exe"))
        cfg["presets"] = ["WhatsApp Beta"]
        self.assertFalse(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))
        self.assertTrue(app.is_private(cfg, "WhatsApp Beta", "WhatsApp.Root.exe"))

    def test_business_ticked_for_existing_list_users(self):
        cfg = self.load(dict(OLD, presets=["WhatsApp", "Gmail"], private_processes=[],
                             private_title_keywords=[]))
        self.assertEqual(cfg["presets"], ["WhatsApp", "WhatsApp Beta", "WhatsApp Business", "Gmail"])
        cfg["presets"].remove("WhatsApp Business")   # unticked later, saved with business_split
        self.assertNotIn("WhatsApp Business", self.load(cfg)["presets"])

    def test_fresh_install_hides_whatsapp(self):
        cfg = self.load({})
        self.assertTrue(app.is_private(cfg, "WhatsApp", "WhatsApp.Root.exe"))


if __name__ == "__main__":
    unittest.main()
