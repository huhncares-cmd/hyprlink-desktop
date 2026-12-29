"""What the PC sends to the phone waits in a queue: nothing replaces something else, files are tried again."""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import common as qc
from hyprlink_desktop.system import media
from hyprlink_desktop.system import notifications as nmod
from hyprlink_desktop.system import phone

DEVICE = "0a1b"


class PushQueueTests(IsolatedEnvTestCase):
    def _take(self, *keys: str) -> dict:
        return phone.take_pending_pushes(set(keys) or None, device_id=DEVICE)

    def test_replies_arrive_one_after_the_other(self):
        for text in ("one", "two", "three"):
            nmod.queue_phone_reply("chat", text, device_id=DEVICE)
        nmod.queue_phone_dismiss("a", device_id=DEVICE)
        nmod.queue_phone_dismiss("b", device_id=DEVICE)
        first = self._take()
        self.assertEqual((first["pending_reply"]["text"], first["pending_dismiss"]), ("one", "a"))
        self.assertEqual([self._take()["pending_reply"]["text"] for _ in range(2)], ["two", "three"])
        self.assertEqual(self._take(), {})

    def test_waiting_pushes_of_the_version_before_are_delivered(self):
        qc.write_json(phone._phone_path(), {f"pending_reply@{DEVICE}": {"key": "k", "text": "old"}, "pending_ping": 5})
        self.assertEqual(self._take(), {"pending_reply": {"key": "k", "text": "old"}, "pending_ping": 5})
        self.assertEqual(self._take(), {})

    def test_what_is_not_allowed_stays_in_the_queue(self):
        phone._queue_push(f"pending_clipboard@{DEVICE}", "text")
        self.assertEqual(self._take("pending_ping"), {})
        self.assertEqual(self._take("pending_clipboard"), {"pending_clipboard": "text"})

    def test_ringing_is_not_repeated_and_the_queue_is_limited(self):
        for i in range(80):
            phone._queue_push(f"pending_ping@{DEVICE}", i)
            phone._queue_push(f"pending_reply@{DEVICE}", {"key": "k", "text": str(i)})
        first = self._take()
        self.assertEqual((first["pending_ping"], first["pending_reply"]["text"]), (79, "30"))
        self.assertNotIn("pending_ping", self._take())


class FileQueueTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = 1_000_000.0
        for target, name, value in ((phone.time, "time", lambda: self.clock), (phone, "_target_device", lambda: DEVICE), (phone, "phone_status", lambda message="": {})):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ("a.txt", "b.txt"):
            (self.tmp / name).write_text(name)
            phone.phone_share_file(str(self.tmp / name))

    def _next(self) -> dict | None:
        return phone.take_pending_pushes(device_id=DEVICE).get("pending_file")

    def test_two_files_both_arrive(self):
        names = []
        while file := self._next():
            with phone.pushed_file_transfer(file["id"]) as transfer:
                transfer.done = True
                self.assertTrue(phone.pushed_file(file["id"]).is_file())
            names.append(file["name"])
        self.assertEqual(names, ["a.txt", "b.txt"])
        self.clock += 3600
        self.assertIsNone(self._next())

    def test_a_broken_download_is_offered_again_but_not_forever(self):
        first = self._next()
        with self.assertRaises(ConnectionResetError), phone.pushed_file_transfer(first["id"]):
            raise ConnectionResetError
        self.assertEqual(self._next()["name"], "b.txt")  # the other one does not wait for it
        self.assertIsNone(self._next())
        again = []
        for _ in range(6):
            self.clock += 61
            again.append((self._next() or {}).get("id"))
        self.assertEqual(again.count(first["id"]), 2)

    def test_a_running_download_is_not_offered_a_second_time(self):
        file = self._next()
        with phone.pushed_file_transfer(file["id"]) as transfer:
            transfer.done = True
            self.clock += 600
            self.assertEqual(self._next()["name"], "b.txt")
        self.clock += 600
        self.assertEqual(self._next()["name"], "b.txt")

    def test_old_apps_are_not_sent_what_they_would_drop(self):
        big = self.tmp / "film.mkv"
        with big.open("wb") as fh:
            fh.truncate(phone._OLD_APP_FILE_LIMIT + 1)
        waiting = len(phone._phone_state()[f"pending_file@{DEVICE}"])
        for streams, sent in ((False, 0), (True, 1)):
            phone.update_phone(device_id=DEVICE, app_version="3.4.0", file_stream=streams)
            phone.update_phone(device_id=DEVICE, app_version="3.4.0")  # /media/wait does not know
            self.assertEqual(phone.phone_share_file(str(big)).get("ok"), None if streams else False)
            self.assertEqual(len(phone._phone_state()[f"pending_file@{DEVICE}"]), waiting + sent)

    def test_several_files_can_be_picked(self):
        picked = [str(self.tmp / "a.txt"), str(self.tmp / "gone.txt"), str(self.tmp / "b.txt")]
        with mock.patch.object(phone, "_pick_files", return_value=picked):
            phone.phone_share_file()
        self.assertEqual([i["name"] for i in phone._phone_state()[f"pending_file@{DEVICE}"]], ["a.txt", "b.txt", "a.txt", "b.txt"])

    def test_old_files_are_dropped(self):
        self.clock += 13 * 3600
        self.assertIsNone(self._next())

    def test_a_file_is_announced_only_when_it_can_be_fetched(self):
        def waits() -> str:
            return phone.pushes_waiting({"pending_file"}, device_id=DEVICE)

        first = waits()
        self.assertTrue(first)
        self.assertEqual(phone.pushes_waiting({"pending_ping"}, device_id=DEVICE), "")
        self._next()
        second = waits()  # b.txt is left
        self.assertNotIn(second, ("", first))
        self._next()
        self.assertEqual(waits(), "")
        self.clock += 61  # neither was downloaded, so both are there again
        self.assertNotIn(waits(), ("", first, second))


class WaitForPushTests(IsolatedEnvTestCase):
    KINDS = {"pending_ping", "pending_clipboard"}

    def _wait(self, seen: str, timeout: float = 20) -> tuple[str, float]:
        started = time.monotonic()
        res = media.wait_for_media_change(
            "", timeout, include_media=False, include_clipboard=False, push_seen=seen,
            pushes=lambda: phone.pushes_waiting(self.KINDS, device_id=DEVICE),
        )
        return res["push"], time.monotonic() - started

    def test_the_phone_hears_about_a_push_at_once_and_only_once(self):
        threading.Timer(0.3, phone._queue_push, (f"pending_clipboard@{DEVICE}", "text")).start()
        told, took = self._wait("-")
        self.assertTrue(told)
        self.assertLess(took, 1.5)
        self.assertEqual(self._wait(told, 1)[0], told)  # waits, although it is still there

        def fetched_and_sent_again() -> None:
            phone.take_pending_pushes(self.KINDS, device_id=DEVICE)
            time.sleep(2.3)
            phone._queue_push(f"pending_clipboard@{DEVICE}", "text")

        threading.Thread(target=fetched_and_sent_again, daemon=True).start()
        again, took = self._wait(told)
        self.assertEqual(again, told)
        self.assertLess(took, 5)

    def test_apps_that_do_not_ask_for_pushes_get_what_they_know(self):
        phone._queue_push(f"pending_ping@{DEVICE}", 1)
        started = time.monotonic()
        res = media.wait_for_media_change("", 1, include_media=False, include_clipboard=False)
        self.assertNotIn("push", res)
        self.assertGreater(time.monotonic() - started, 0.9)


if __name__ == "__main__":
    unittest.main()
