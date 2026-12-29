"""Unit tests for desktop system modules: files, macros, OTP, scrcpy, clipboard, phone state, and AI helpers."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

from hyprlink_desktop import ai_storage
from hyprlink_desktop import clipboard as clip
from hyprlink_desktop import config
from hyprlink_desktop import desktop as desk
from hyprlink_desktop.ai import parsing as ai_parse
from hyprlink_desktop.system.otp import extract_otp

from _base import IsolatedEnvTestCase


class SystemModuleTests(IsolatedEnvTestCase):
    def test_one_time_codes_are_found_and_nothing_else(self) -> None:
        """The app runs the same examples (android/app/src/test/resources/otp.json)."""
        examples = json.loads((Path(__file__).parent / "data" / "otp.json").read_text(encoding="utf-8"))
        self.assertGreater(len(examples), 30)
        for code, title, text in examples:
            with self.subTest(title=title, text=text):
                self.assertEqual(extract_otp(title, text), code)

    def test_safe_user_path_blocks_traversal_and_paths_outside_home(self) -> None:
        self.assertIsNone(desk.safe_user_path("/etc/passwd"))
        self.assertIsNone(desk.safe_user_path("~/../../etc/shadow"))
        ok_path = desk.safe_user_path("~/Downloads")
        self.assertEqual(ok_path, (Path.home() / "Downloads").resolve())

    def test_save_incoming_file_and_list_directory(self) -> None:
        shared = self.tmp / "shared"
        config.save_user_config({"shared_dir": str(shared)})
        saved = desk.save_incoming_file("hello.txt", b"world")
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.read_bytes(), b"world")

        # Duplicate filename gets suffixed rather than overwriting
        saved2 = desk.save_incoming_file("hello.txt", b"second")
        self.assertNotEqual(saved, saved2)
        self.assertEqual(saved2.read_bytes(), b"second")

        listing = desk.list_directory("")
        names = [f["name"] for f in listing["files"]]
        self.assertIn("hello.txt", names)

    def test_macros_crud(self) -> None:
        self.assertEqual(desk.list_macros(), [])
        saved = desk.save_macro({"id": "m1", "label": "Copy", "kind": "keys", "key": "c", "mods": ["ctrl"]})
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["label"], "Copy")

        updated = desk.save_macro({"id": "m1", "label": "Copy All", "kind": "keys", "key": "c", "mods": ["ctrl"]})
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["label"], "Copy All")

        after_del = desk.delete_macro("m1")
        self.assertEqual(after_del, [])

    def test_scrcpy_rejects_shell_injection_package_names(self) -> None:
        for bad_pkg in ("com.example.app; id", "$(whoami)", "com.app && rm -rf /", "notapackage"):
            res = desk.launch_scrcpy(package=bad_pkg)
            self.assertFalse(res["ok"])
            self.assertIn("Invalid Android package name", res["error"])

    def test_clipboard_history_pin_delete_clear(self) -> None:
        clip.record_clipboard("first entry")
        clip.record_clipboard("second entry")
        hist = clip.clipboard_history()
        self.assertEqual(len(hist), 2)
        first_id = hist[1]["id"]
        second_id = hist[0]["id"]

        hist = clip.clipboard_action("pin", first_id)
        self.assertTrue(next(h for h in hist if h["id"] == first_id)["pinned"])

        hist = clip.clipboard_action("clear", "")
        # Clear preserves pinned entries
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["id"], first_id)

        hist = clip.clipboard_action("delete", first_id)
        self.assertEqual(hist, [])
        self.assertNotEqual(first_id, second_id)

    def test_ai_storage_sessions_config_and_safe_defaults(self) -> None:
        cfg = ai_storage.load_config()
        self.assertFalse(cfg["system_actions"])
        self.assertFalse(cfg["attach_screenshot"])
        self.assertFalse(cfg["screen_context"])
        self.assertFalse(cfg["memory_writes"])

        s1 = ai_storage.create_session()
        ai_storage.rename_session(s1["id"], "My Standalone Chat")
        loaded = ai_storage.load_session(s1["id"])
        self.assertEqual(loaded["title"], "My Standalone Chat")
        ai_storage.delete_session(s1["id"])
        self.assertIsNone(ai_storage.load_session(s1["id"]))

        cfg, refetch = ai_storage.apply_config_update(
            {"provider": "custom", "base_url": "http://localhost:11434/v1", "api_keys": {"custom": "test-key"}}
        )
        self.assertTrue(refetch)
        self.assertEqual(cfg["provider"], "custom")
        self.assertEqual(cfg["base_url"], "http://localhost:11434/v1")
        self.assertEqual(cfg["api_keys"]["custom"], "test-key")

    def test_ai_parsing_title_thinking_and_tool_calls(self) -> None:
        clean, title = ai_parse.strip_title("Hello world\n<chat_title>Quick Greeting</chat_title>")
        self.assertEqual(clean, "Hello world")
        self.assertEqual(title, "Quick Greeting")

        vis, thought = ai_parse.split_thinking("<think>step 1</think>Final answer")
        self.assertEqual(vis, "Final answer")
        self.assertEqual(thought, "step 1")

        text, calls = ai_parse.extract_tool_calls('Running check\n<run_cmd desc="Disk">df -h</run_cmd>')
        self.assertEqual(text, "Running check")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "run_system_command")
        self.assertEqual(calls[0][1]["command"], "df -h")

    def test_phone_state_update_and_pending_pushes(self) -> None:
        desk.update_phone(ip="192.168.1.50", name="Test Phone", battery=82, charging=True)
        st = desk._phone_state()
        self.assertEqual(st["ip"], "192.168.1.50")
        self.assertEqual(st["name"], "Test Phone")
        self.assertEqual(st["battery"], 82)
        self.assertTrue(st["charging"])

        # Loopback IP should never overwrite real LAN IP
        desk.update_phone(ip="127.0.0.1", battery=80)
        self.assertEqual(desk._phone_state()["ip"], "192.168.1.50")
        self.assertEqual(desk._phone_state()["battery"], 80)

    def test_notification_queue_reply_action_dismiss(self) -> None:
        self.assertFalse(desk.queue_phone_reply("", "hi")["ok"])
        self.assertTrue(desk.queue_phone_reply("notif_1", "On my way")["ok"])
        self.assertTrue(desk.queue_phone_action("notif_1", 0)["ok"])
        self.assertTrue(desk.queue_phone_dismiss("notif_1")["ok"])
        pushes = desk.take_pending_pushes()
        self.assertEqual(pushes["pending_reply"]["text"], "On my way")
        self.assertEqual(pushes["pending_notif_action"]["index"], 0)
        self.assertEqual(pushes["pending_dismiss"], "notif_1")

    def test_notification_deduplicates_unchanged_standing_and_old_repost(self) -> None:
        from hyprlink_desktop.system import notifications as nmod

        nmod.clear_phone_notifications()
        nmod._NOTIF_RECENT.clear()
        nmod._NOTIF_SEEN_EVENTS.clear()

        with mock.patch("shutil.which", return_value=None):
            first = desk.handle_phone_notification(
                {
                    "key": "0|com.example.chat|1|chatA|1000",
                    "package": "com.example.chat",
                    "app_name": "Messenger",
                    "title": "Alice",
                    "text": "on my way",
                    "when_ms": 1700000001000,
                }
            )
            self.assertTrue(first["ok"])
            self.assertFalse(first.get("deduplicated", False))

            # Simulate >15s later: app silently re-posts the exact same standing notification
            nmod._NOTIF_RECENT.clear()
            repost_same_key = desk.handle_phone_notification(
                {
                    "key": "0|com.example.chat|1|chatA|1000",
                    "package": "com.example.chat",
                    "app_name": "Messenger",
                    "title": "Alice",
                    "text": "on my way",
                    "when_ms": 1700000001000,
                }
            )
            self.assertTrue(repost_same_key.get("deduplicated"))

            # Same old message re-posted under a brand new key (e.g. after app refresh)
            repost_new_key = desk.handle_phone_notification(
                {
                    "key": "0|com.example.chat|2|chatA|1000",
                    "package": "com.example.chat",
                    "app_name": "Messenger",
                    "title": "Alice",
                    "text": "on my way",
                    "when_ms": 1700000001000,
                }
            )
            self.assertTrue(repost_new_key.get("deduplicated"))

            # Genuinely new message in the same chat MUST pass through
            fresh = desk.handle_phone_notification(
                {
                    "key": "0|com.example.chat|1|chatA|1000",
                    "package": "com.example.chat",
                    "app_name": "Messenger",
                    "title": "Alice",
                    "text": "at the door",
                    "when_ms": 1700000060000,
                }
            )
            self.assertTrue(fresh["ok"])
            self.assertFalse(fresh.get("deduplicated", False))
