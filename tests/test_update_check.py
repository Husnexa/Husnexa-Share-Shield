import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
import urllib.error  # noqa: E402
from unittest import mock  # noqa: E402

import app  # noqa: E402

REPO = "Husnexa/Husnexa-Share-Shield"
PAGE = f"https://github.com/{REPO}/releases/tag/v9.0.0"
SETUP = f"https://github.com/{REPO}/releases/download/v9.0.0/HusnexaShareShield-Setup.exe"


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self, *a):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def release(tag="v9.0.0", html_url=PAGE, assets=None):
    d = {"tag_name": tag, "html_url": html_url, "assets": assets or []}
    if tag is None:
        del d["tag_name"]
    return d


def setup_asset(url=SETUP, size=5_000_000):
    return {"name": "HusnexaShareShield-Setup.exe", "browser_download_url": url, "size": size}


class CheckForUpdateTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(app, "VERSION", "1.3.1")
        p.start()
        self.addCleanup(p.stop)

    def check(self, body=None, side_effect=None):
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        with mock.patch("urllib.request.urlopen") as urlopen:
            if side_effect is not None:
                urlopen.side_effect = side_effect
            else:
                urlopen.return_value = _Resp(body)
            result = app.check_for_update()
        return result, urlopen

    def test_repo_is_new_name(self):
        self.assertEqual(app.UPDATE_REPO, REPO)

    def test_request_url_uses_update_repo(self):
        _, urlopen = self.check(release(tag="v1.3.1"))
        req = urlopen.call_args.args[0]
        url = req.full_url if hasattr(req, "full_url") else req
        self.assertEqual(url, f"https://api.github.com/repos/{app.UPDATE_REPO}/releases/latest")
        self.assertTrue(req.get_header("User-agent"))

    def test_newer_with_setup_asset(self):
        result, _ = self.check(release(assets=[setup_asset()]))
        self.assertEqual(result, ("v9.0.0", PAGE, (SETUP, 5_000_000)))

    def test_newer_with_old_repo_name_asset(self):
        old = SETUP.replace(REPO, "Husnexa/HusnexaShareShield")
        result, _ = self.check(release(assets=[setup_asset(old)]))
        self.assertEqual(result, ("v9.0.0", PAGE, (old, 5_000_000)))

    def test_newer_without_asset(self):
        result, _ = self.check(release(assets=[]))
        self.assertEqual(result, ("v9.0.0", PAGE, None))

    def test_newer_with_foreign_asset(self):
        evil = SETUP.replace(REPO, "Evil/HusnexaShareShield")
        result, _ = self.check(release(assets=[setup_asset(evil)]))
        self.assertEqual(result, ("v9.0.0", PAGE, None))

    def test_missing_html_url_falls_back(self):
        result, _ = self.check(release(html_url=None, assets=[setup_asset()]))
        self.assertEqual(result, ("v9.0.0", f"https://github.com/{REPO}/releases/latest", (SETUP, 5_000_000)))

    def test_patch_bump_is_newer(self):
        result, _ = self.check(release(tag="v1.3.2", assets=[setup_asset()]))
        self.assertEqual(result[0], "v1.3.2")
        result, _ = self.check(release(tag="1.4", assets=[]))
        self.assertEqual(result, ("1.4", PAGE, None))

    def test_same_version(self):
        self.assertIsNone(self.check(release(tag="v1.3.1", assets=[setup_asset()]))[0])
        self.assertIsNone(self.check(release(tag="1.3.1"))[0])

    def test_older_version(self):
        self.assertIsNone(self.check(release(tag="v1.3.0", assets=[setup_asset()]))[0])
        self.assertIsNone(self.check(release(tag="v1.2.9"))[0])

    def test_missing_tag(self):
        self.assertIs(self.check(release(tag=None))[0], False)
        self.assertIs(self.check(release(tag=""))[0], False)

    def test_network_error(self):
        self.assertIs(self.check(side_effect=urllib.error.URLError("offline"))[0], False)
        self.assertIs(self.check(side_effect=TimeoutError())[0], False)

    def test_http_error(self):
        err = urllib.error.HTTPError("u", 403, "rate limited", {}, None)
        self.addCleanup(err.close)
        self.assertIs(self.check(side_effect=err)[0], False)

    def test_bad_json(self):
        self.assertIs(self.check(b"<html>not json")[0], False)
        self.assertIs(self.check(b"[1, 2]")[0], False)

    def test_version_tuple(self):
        self.assertEqual(app._version_tuple("v1.3.1"), (1, 3, 1))
        self.assertEqual(app._version_tuple(" V2.0 "), (2, 0))
        self.assertGreater(app._version_tuple("1.10.0"), app._version_tuple("1.9.9"))


class _StopAfter:
    """Fake sleep: records each delay and sets stop after n calls."""

    def __init__(self, stop, n):
        self.stop, self.n, self.delays = stop, n, []

    def __call__(self, delay):
        self.delays.append(delay)
        if len(self.delays) >= self.n:
            self.stop.set()


class UpdateCheckLoopTests(unittest.TestCase):
    def run_loop(self, results):
        stop = threading.Event()
        sleep = _StopAfter(stop, len(results))
        calls = []
        with mock.patch.object(app, "check_for_update", side_effect=list(results)) as check:
            app.update_check_loop(lambda *a: calls.append(a), stop, sleep=sleep)
        self.assertEqual(check.call_count, len(results))
        return calls, sleep.delays

    def test_update_found(self):
        inst = (SETUP, 123)
        calls, delays = self.run_loop([("v9.0.0", PAGE, inst)])
        self.assertEqual(calls, [("v9.0.0", PAGE, inst)])
        self.assertEqual(delays, [app.UPDATE_RECHECK])

    def test_update_without_installer(self):
        calls, delays = self.run_loop([("v9.0.0", PAGE, None)])
        self.assertEqual(calls, [("v9.0.0", PAGE, None)])
        self.assertEqual(delays, [app.UPDATE_RECHECK])

    def test_up_to_date(self):
        calls, delays = self.run_loop([None, None])
        self.assertEqual(calls, [])
        self.assertEqual(delays, [app.UPDATE_RECHECK, app.UPDATE_RECHECK])

    def test_failures_back_off_and_cap(self):
        n = len(app.UPDATE_RETRY) + 2
        calls, delays = self.run_loop([False] * n)
        self.assertEqual(calls, [])
        expected = list(app.UPDATE_RETRY) + [app.UPDATE_RETRY[-1]] * 2
        self.assertEqual(delays, expected)
        self.assertEqual(delays, sorted(delays))

    def test_success_resets_back_off(self):
        upd = ("v9.0.0", PAGE, (SETUP, 1))
        calls, delays = self.run_loop([False, False, None, False, upd, False])
        R = app.UPDATE_RETRY
        self.assertEqual(delays, [R[0], R[1], app.UPDATE_RECHECK, R[0], app.UPDATE_RECHECK, R[0]])
        self.assertEqual(calls, [upd])

    def test_on_update_called_every_time(self):
        upd = ("v9.0.0", PAGE, None)
        calls, _ = self.run_loop([upd, upd])
        self.assertEqual(calls, [upd, upd])

    def test_stop_already_set(self):
        stop = threading.Event()
        stop.set()
        with mock.patch.object(app, "check_for_update") as check:
            app.update_check_loop(lambda *a: None, stop, sleep=lambda d: None)
        check.assert_not_called()

    def test_default_sleep_is_stop_wait(self):
        stop = threading.Event()
        waits = []

        def fake_wait(timeout=None):
            waits.append(timeout)
            stop.set()
            return True

        stop.wait = fake_wait
        with mock.patch.object(app, "check_for_update", return_value=None):
            app.update_check_loop(lambda *a: None, stop)
        self.assertEqual(waits, [app.UPDATE_RECHECK])


if __name__ == "__main__":
    unittest.main()
