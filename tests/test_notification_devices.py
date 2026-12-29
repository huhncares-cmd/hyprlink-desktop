"""Phone notifications (and their 2FA codes) belong to the paired device that sent them."""

from __future__ import annotations

import threading
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.system import notifications as nmod

from _base import IsolatedEnvTestCase
from test_security import pair_test_device
import test_security_hardening as _hardening


class _SyncThread:
    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


class NotificationDeviceTests(IsolatedEnvTestCase):
    _raw_call = _hardening.SecurityHardeningTests._raw_call
    _call = _hardening.SecurityHardeningTests._call

    def setUp(self) -> None:
        super().setUp()
        # A zero semaphore keeps every desktop popup (notify-send) from being spawned.
        for patcher in (mock.patch.object(qc, "notify"), mock.patch.object(nmod, "_NOTIF_SEM", threading.Semaphore(0))):
            patcher.start()
            self.addCleanup(patcher.stop)
        nmod.clear_phone_notifications()
        nmod._NOTIF_RECENT.clear()
        nmod._NOTIF_SEEN_EVENTS.clear()
        nmod._PHONE_ACTION_QUEUE.clear()
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        import ssl

        self.ssl_ctx = ssl._create_unverified_context()
        self.dev_a = pair_test_device("Phone A", "10.0.0.31")
        self.dev_b = pair_test_device("Phone B", "10.0.0.32")
        self.local = sec.create_local_token(ttl=120)
        code, _ = self._call("POST", "/api/v1/phone/notification", {
            "key": "0|com.bank|7|null|10100", "package": "com.bank", "app_name": "Bank",
            "title": "Login", "text": "Your code is 482913", "can_reply": True,
            "actions": [{"index": 0, "title": "Approve"}],
        }, token=self.dev_a["token"])
        self.assertEqual(code, 200)
        self.ref_a = f"{self.dev_a['device_id']}:0|com.bank|7|null|10100"

    def _listed(self, token: str) -> list[dict]:
        code, res = self._call("GET", "/api/v1/phone/notifications", token=token)
        self.assertEqual(code, 200)
        return res["notifications"]

    def test_each_phone_lists_only_its_own_notifications(self):
        mine = self._listed(self.dev_a["token"])
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["otp"], "482913")
        self.assertEqual(mine[0]["device_name"], "Phone A")
        self.assertEqual(mine[0]["ref"], self.ref_a)
        self.assertEqual(self._listed(self.dev_b["token"]), [])
        self.assertEqual(len(self._listed(self.local)), 1)  # the desktop itself sees everything

    def test_another_phone_cannot_act_on_a_foreign_notification(self):
        for path, body in (
            ("/api/v1/phone/reply", {"key": self.ref_a, "text": "hi"}),
            ("/api/v1/phone/action", {"key": self.ref_a, "index": 0}),
            ("/api/v1/phone/dismiss", {"key": self.ref_a}),
            ("/api/v1/phone/copy-code", {"key": self.ref_a}),
        ):
            with self.subTest(path):
                code, res = self._call("POST", path, body, token=self.dev_b["token"])
                self.assertEqual(code, 403, res)
        self.assertEqual(nmod._PHONE_ACTION_QUEUE, [])

    def test_desktop_reply_reaches_only_the_owning_phone(self):
        # No phone long-polls right now, so the reply is parked as a push for /live.
        code, res = self._call("POST", "/api/v1/phone/action", {"key": self.ref_a, "index": 0}, token=self.local)
        self.assertEqual((code, res.get("ok")), (200, True))
        _, live_b = self._call("GET", "/api/v1/live", token=self.dev_b["token"])
        self.assertNotIn("pending_notif_action", live_b["desktop_push"])
        _, live_a = self._call("GET", "/api/v1/live", token=self.dev_a["token"])
        self.assertEqual(live_a["desktop_push"]["pending_notif_action"], {"key": "0|com.bank|7|null|10100", "index": 0})

    def test_dismissing_on_the_desktop_removes_the_entry(self):
        code, res = self._call("POST", "/api/v1/phone/dismiss", {"key": self.ref_a}, token=self.local)
        self.assertEqual((code, res.get("ok")), (200, True))
        self.assertEqual(nmod.phone_notifications(), [])
        _, live_a = self._call("GET", "/api/v1/live", token=self.dev_a["token"])
        self.assertEqual(live_a["desktop_push"]["pending_dismiss"], "0|com.bank|7|null|10100")

    def test_only_the_desktop_copies_a_code_and_it_stays_out_of_the_history(self):
        from hyprlink_desktop import desktop as desk

        with mock.patch.object(desk, "write_clipboard") as write:
            code, res = self._call("POST", "/api/v1/phone/copy-code", {"key": self.ref_a}, token=self.dev_a["token"])
            self.assertEqual(code, 403, res)
            write.assert_not_called()
            code, res = self._call("POST", "/api/v1/phone/copy-code", {"key": self.ref_a}, token=self.local)
            self.assertEqual((code, res.get("ok")), (200, True))
            write.assert_called_once_with("482913", record_history=False)

    def test_long_poll_commands_are_delivered_per_device(self):
        got: dict[str, list] = {}

        def wait(name: str, dev: str) -> None:
            got[name] = nmod.wait_phone_commands(1.5, device_id=dev)

        waiters = [threading.Thread(target=wait, args=(n, d)) for n, d in (("a", self.dev_a["device_id"]), ("b", self.dev_b["device_id"]))]
        for t in waiters:
            t.start()
        for _ in range(100):
            if len(nmod._ACTION_WAITERS) == 2:
                break
            threading.Event().wait(0.01)
        nmod.queue_phone_reply("0|com.bank|7|null|10100", "on my way", device_id=self.dev_a["device_id"])
        for t in waiters:
            t.join(3)
        self.assertEqual(got["a"], [{"type": "reply", "key": "0|com.bank|7|null|10100", "text": "on my way"}])
        self.assertEqual(got["b"], [])

    def test_same_key_from_two_phones_is_kept_apart(self):
        self._call("POST", "/api/v1/phone/notification", {
            "key": "0|com.bank|7|null|10100", "package": "com.bank", "title": "Login", "text": "Your code is 482913",
        }, token=self.dev_b["token"])
        stored = nmod.phone_notifications()
        self.assertEqual({x["device_id"] for x in stored}, {self.dev_a["device_id"], self.dev_b["device_id"]})
        self.assertEqual(nmod.resolve_notification_target(self.ref_a, caller_device="", is_local=True),
                         (self.dev_a["device_id"], "0|com.bank|7|null|10100"))

    def test_desktop_popup_names_the_source_device(self):
        with mock.patch.object(nmod, "_NOTIF_SEM", threading.Semaphore(1)), \
                mock.patch.object(nmod, "Toast") as toast, \
                mock.patch.object(nmod.threading, "Thread", _SyncThread):
            toast.return_value.wait.return_value = ""
            nmod.handle_phone_notification(
                {"key": "k1", "package": "com.chat", "app_name": "Chat", "title": "Anna", "text": "Hallo", "can_reply": True},
                device_id=self.dev_a["device_id"], device_name="Phone A",
            )
        self.assertEqual(toast.call_args.kwargs["app_name"], "HyprLink · Phone A")
        self.assertEqual(toast.call_args.kwargs["hints"]["x-hyprlink-reply-key"], f"{self.dev_a['device_id']}:k1")

    def test_desktop_pushes_reach_only_the_phone_in_contact(self):
        from hyprlink_desktop.system import phone as phone_mod

        shared = self.tmp / "report.pdf"
        shared.write_bytes(b"x")
        for mine, other in ((self.dev_a, self.dev_b), (self.dev_b, self.dev_a)):
            self._call("GET", "/api/v1/live", token=mine["token"])
            with mock.patch.object(phone_mod.clip, "read_clipboard", return_value="private text"), \
                    mock.patch.object(qc, "run", return_value=None):
                phone_mod.phone_send_clipboard()
                phone_mod.phone_share_file(str(shared))
                phone_mod.phone_ping()
            allowed = {"pending_clipboard", "pending_file", "pending_ping"}
            self.assertEqual(phone_mod.take_pending_pushes(allowed, device_id=other["device_id"]), {})
            got = phone_mod.take_pending_pushes(allowed, device_id=mine["device_id"])
            self.assertEqual(set(got), allowed)
            self.assertEqual(got["pending_clipboard"], "private text")

    def test_the_answer_says_whether_the_phone_is_there(self):
        from hyprlink_desktop.system import phone as phone_mod

        shared = self.tmp / "report.pdf"
        shared.write_bytes(b"x")

        def answers() -> list[tuple[bool, str]]:
            with mock.patch.object(phone_mod.clip, "read_clipboard", return_value="text"), mock.patch.object(phone_mod, "_adb_device", return_value={}):
                sent = [phone_mod.phone_send_clipboard(), phone_mod.phone_share_file(str(shared)), phone_mod.phone_ping()]
            return [(res["ok"], res["action_message"]) for res in sent]

        self._call("GET", "/api/v1/live", token=self.dev_a["token"])
        self.assertEqual(answers(), [(True, "Clipboard sent"), (True, "Sending report.pdf…"), (True, "Ringing your phone…")])
        with mock.patch.object(phone_mod, "_RECENT_S", -1):
            self.assertEqual(answers(), [(True, "Your phone is not connected right now. It gets this as soon as it is back.")] * 3)
        sec.revoke_devices()
        self.assertEqual(answers(), [(False, "This PC is not paired with a phone")] * 3)

    def test_nothing_is_parked_for_a_phone_that_is_paired_later(self):
        from hyprlink_desktop.system import phone as phone_mod

        sec.revoke_devices()
        with mock.patch.object(phone_mod.clip, "read_clipboard", return_value="old secret"):
            phone_mod.phone_send_clipboard()
        later = pair_test_device("Phone C", "10.0.0.33")
        self.assertEqual(phone_mod.take_pending_pushes(device_id=later["device_id"]), {})

    def test_live_records_the_reporting_devices_app_version(self):
        from hyprlink_desktop.system import phone as phone_mod
        from hyprlink_desktop.version import MIN_APP_VERSION, VERSION

        _, live = self._call("GET", "/api/v1/live?app_version=2.4.0&model=Pixel", token=self.dev_a["token"])
        self.assertEqual(live["desktop_version"], VERSION)
        self.assertEqual(live["min_app_version"], MIN_APP_VERSION)
        self._call("GET", "/api/v1/live?app_version=..%2F1", token=self.dev_b["token"])
        versions = phone_mod.phone_app_versions()
        self.assertEqual(versions[self.dev_a["device_id"]]["version"], "2.4.0")
        self.assertNotIn(self.dev_b["device_id"], versions)
