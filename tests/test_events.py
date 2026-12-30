"""Changes are reported instead of asked for. Without the helper programs it still works."""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from hyprlink_desktop import clipboard as clip
from hyprlink_desktop import events
from hyprlink_desktop.system import media, phone

from _base import IsolatedEnvTestCase


def until(check, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


class WatcherTests(unittest.TestCase):
    def watcher(self, *commands: list[str]) -> tuple[events.Watcher, list[bytes]]:
        lines: list[bytes] = []
        w = events.Watcher("test", list(commands), lines.append)
        w.LINGER = 0.3
        w.RETRY = 0.6
        self.addCleanup(lambda: until(lambda: w._thread is None))
        return w, lines

    def test_it_runs_only_while_somebody_needs_it(self) -> None:
        w, lines = self.watcher(["sh", "-c", "echo one; printf two; sleep 0.1; echo ' three'; exec sleep 60"])
        self.assertFalse(w.alive)
        with w.needed():
            with w.needed():
                self.assertTrue(until(lambda: w.alive and len(lines) == 2))
            self.assertEqual(lines, [b"one", b"two three"])
            time.sleep(0.7)
            self.assertTrue(w.alive)
        self.assertTrue(until(lambda: w._thread is None and not w.alive))

    def test_the_second_program_takes_over_and_a_dead_one_comes_back(self) -> None:
        w, lines = self.watcher(["hyprlink-no-such-program"], ["sh", "-c", "exit 1"], ["sh", "-c", "echo here; sleep 1.1"])
        with w.needed():
            self.assertTrue(until(lambda: w.alive))
            self.assertTrue(until(lambda: not w.alive))
            self.assertTrue(until(lambda: len(lines) == 2))

    def test_what_counts_as_a_change(self) -> None:
        before = events.CHANGES.count
        for line in (b"Event 'new' on client #5", b"Event 'change' on sink-input #5", b""):
            events._on_volume(line)
        events._on_player(b"NameAcquired")
        self.assertEqual(events.CHANGES.count, before)
        events._on_volume(b"Event 'change' on sink #56")
        events._on_volume(b"Event 'change' on server")
        events._on_player(b'{"member":"Seeked"}')
        self.assertEqual(events.CHANGES.count, before + 3)


class SeekTests(unittest.TestCase):
    """The phone counts the seconds itself, so only another place in the track is news."""

    def setUp(self) -> None:
        self.now, self.jumps = 100.0, media._Jumps()
        patcher = mock.patch.object(media.time, "monotonic", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _count(self, after: float, at: int, playing: bool = True, title: str = "a") -> int:
        self.now += after
        return self.jumps.seen({"player": "p", "title": title, "position_sec": at, "playing": playing})

    def test_playing_pausing_and_the_next_track_are_no_jumps(self) -> None:
        steps = [(0, 10), (1, 11), (0.3, 11), (110, 121), (1, 122, False), (600, 122, False), (0.2, 122), (3, 125), (1, 0, True, "b"), (5, 5, True, "b")]
        self.assertEqual({self._count(*step) for step in steps}, {0})

    def test_players_that_hardly_know_their_position_are_no_jumps(self) -> None:
        for steps in ([(0, 0)] + [(30, 0)] * 5, [(0, 10), *[(1, 10)] * 7, (1, 18), (4, 18), (4, 26)]):
            self.jumps = media._Jumps()
            self.assertEqual({self._count(*step) for step in steps}, {0})

    def test_moving_in_the_track_is_one_jump(self) -> None:
        self._count(0, 100)
        self.assertEqual([self._count(1, 160), self._count(1, 161), self._count(1, 20), self._count(1, 21)], [1, 1, 2, 2])
        self.assertEqual([self._count(0, 21, False), self._count(5, 50, False), self._count(5, 50, False)], [2, 3, 3])

    def test_the_phone_hears_about_its_own_request(self) -> None:
        with mock.patch.object(media.qc, "run", return_value=None):
            before = media.media_state()["sig"]
            self.assertEqual(media.media_state()["sig"], before)
            self.assertNotEqual(media.media_control(position=12.5)["sig"], before)


class WaitTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.sig, self.reads = "a", 0

        def state() -> dict:
            self.reads += 1
            return {"ok": True, "sig": self.sig}

        quiet = [events.Watcher(n, [["sleep", "30"]], lambda _l: None) for n in ("p", "v")]
        for w in quiet:
            w.LINGER = 0.1
        for patch in (mock.patch.object(media, "media_state", state), mock.patch.object(events, "PLAYER", quiet[0]), mock.patch.object(events, "VOLUME", quiet[1])):
            patch.start()
            self.addCleanup(patch.stop)
        self.quiet = quiet

    def tearDown(self) -> None:
        self.assertTrue(until(lambda: all(w._thread is None for w in self.quiet)))
        super().tearDown()

    def test_nothing_is_asked_while_nothing_happens(self) -> None:
        with self.quiet[0].needed(), self.quiet[1].needed():
            self.assertTrue(until(lambda: all(w.alive for w in self.quiet)))
            started = time.monotonic()
            self.assertEqual(media.wait_for_media_change("a", 2.5)["sig"], "a")
            self.assertGreater(time.monotonic() - started, 2.4)
            self.assertEqual(self.reads, 1)

    def test_a_change_is_there_at_once(self) -> None:
        with self.quiet[0].needed(), self.quiet[1].needed():
            self.assertTrue(until(lambda: all(w.alive for w in self.quiet)))

            def change() -> None:
                self.sig = "b"
                events.CHANGES.notify()

            threading.Timer(0.3, change).start()
            started = time.monotonic()
            self.assertEqual(media.wait_for_media_change("a", 20)["sig"], "b")
            self.assertLess(time.monotonic() - started, 1.5)

    def test_without_the_programs_it_asks_as_before(self) -> None:
        for w in self.quiet:
            w.commands = [["hyprlink-no-such-program"]]
            w.RETRY = 0.1
        threading.Timer(0.3, lambda: setattr(self, "sig", "b")).start()
        started = time.monotonic()
        self.assertEqual(media.wait_for_media_change("a", 20)["sig"], "b")
        self.assertLess(time.monotonic() - started, 3.0)

    def test_the_clipboard_wakes_a_phone_even_without_media(self) -> None:
        for allowed in (True, False):
            with mock.patch.object(clip, "clipboard_seq", lambda: self.reads_clip):
                self.reads_clip = 5

                def copied() -> None:
                    self.reads_clip = 6
                    events.CHANGES.notify()

                threading.Timer(0.3, copied).start()
                started = time.monotonic()
                self.assertIn("clipboard", media.wait_for_media_change("a", 20, 5, include_media=allowed))
                self.assertLess(time.monotonic() - started, 1.5)

    def test_a_removed_phone_is_let_go(self) -> None:
        started = time.monotonic()
        self.assertTrue(media.wait_for_media_change("a", 20, is_authorized=lambda: False).get("revoked"))
        self.assertLess(time.monotonic() - started, 4.5)


class AdbTests(IsolatedEnvTestCase):
    def test_tries_for_nothing_become_rare(self) -> None:
        clock = [1000.0]
        tries: list[float] = []
        answer = [""]

        def connect(_ip: str) -> str:
            tries.append(clock[0])
            return answer[0]

        class Now:
            def __init__(self, target, daemon) -> None:
                self.start = target

        fresh = {"ip": "", "asked": 0.0, "next": 0.0, "pause": phone._ADB_PAUSE_MIN}
        with mock.patch.object(phone, "_ADB_TRIES", fresh), mock.patch.object(phone.shutil, "which", return_value="adb"), \
                mock.patch.object(phone, "_connect_wireless_adb_sync", connect), mock.patch.object(phone.threading, "Thread", Now), \
                mock.patch.object(phone.time, "monotonic", lambda: clock[0]):
            def requests(seconds: int, ip: str = "10.0.0.2") -> list[float]:
                tries.clear()
                for _ in range(seconds // 25):
                    phone.maybe_autoconnect_adb(ip, trusted=True)
                    clock[0] += 25
                return [b - a for a, b in zip(tries, tries[1:])]

            self.assertEqual(requests(3600), [25, 50, 100, 200, 400, 600, 600, 600, 600])
            self.assertEqual(requests(100, "10.0.0.3")[0], 25)  # another address
            clock[0] += 300
            self.assertEqual(requests(100)[0], 25)  # was away
            answer[0] = "10.0.0.2:5555"
            requests(1200)
            self.assertEqual(requests(300), [75, 75, 75])


if __name__ == "__main__":
    unittest.main()
