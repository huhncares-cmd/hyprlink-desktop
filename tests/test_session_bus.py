"""Notifications reach the server over D-Bus: content never shows up in process arguments."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import session_bus
from hyprlink_desktop.system import notifications as nmod

from _base import IsolatedEnvTestCase

try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = GLib = None

_XML = """
<node><interface name="org.freedesktop.Notifications">
  <method name="GetCapabilities"><arg type="as" direction="out"/></method>
  <method name="GetServerInformation">
    <arg type="s" direction="out"/><arg type="s" direction="out"/>
    <arg type="s" direction="out"/><arg type="s" direction="out"/>
  </method>
  <method name="Notify">
    <arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
    <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
    <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/>
  </method>
  <method name="CloseNotification"><arg type="u" direction="in"/></method>
</interface></node>
"""


class _FakeServer:
    """Notification server on a private bus; `answer` decides what the user clicks."""

    def __init__(self, address: str, capabilities: list[str]) -> None:
        self.address, self.capabilities = address, capabilities
        self.shown: list[dict] = []
        self.closed: list[int] = []
        self.answer = ""
        self.name = "test"
        self._ready = threading.Event()
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        assert self._ready.wait(5)

    def _run(self) -> None:
        self.context.push_thread_default()
        flags = Gio.DBusConnectionFlags
        self.conn = Gio.DBusConnection.new_for_address_sync(
            self.address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        interface = Gio.DBusNodeInfo.new_for_xml(_XML).interfaces[0]
        self.conn.register_object("/org/freedesktop/Notifications", interface, self._on_call, None, None)
        self.conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                            GLib.Variant("(su)", ("org.freedesktop.Notifications", 0)), None,
                            Gio.DBusCallFlags.NONE, 2000, None)
        self._ready.set()
        self.loop.run()

    def _on_call(self, _conn, _sender, _path, _iface, method, params, invocation) -> None:
        args = params.unpack()
        if method == "GetCapabilities":
            invocation.return_value(GLib.Variant("(as)", (self.capabilities,)))
        elif method == "GetServerInformation":
            invocation.return_value(GLib.Variant("(ssss)", (self.name, "x", "1", "1.2")))
        elif method == "Notify":
            nid = len(self.shown) + 1
            self.shown.append(dict(zip(("app", "replaces", "icon", "summary", "body", "actions", "hints"), args)))
            if self.answer:
                # Before the reply on purpose: a fast click must not get lost.
                self._emit("ActionInvoked", "(us)", (nid, self.answer))
            invocation.return_value(GLib.Variant("(u)", (nid,)))
        else:
            self.closed.append(args[0])
            invocation.return_value(None)

    def _emit(self, signal: str, signature: str, values: tuple) -> None:
        self.conn.emit_signal(None, "/org/freedesktop/Notifications", "org.freedesktop.Notifications", signal,
                              GLib.Variant(signature, values))

    def stop(self) -> None:
        self.loop.quit()
        self.thread.join(3)


@unittest.skipUnless(Gio and shutil.which("dbus-daemon"), "needs python-gobject and dbus-daemon")
class _BusCase(IsolatedEnvTestCase):
    capabilities = ["body", "actions"]

    def setUp(self) -> None:
        super().setUp()
        self.bus = subprocess.Popen(
            ["dbus-daemon", "--session", "--nofork", "--nopidfile", "--print-address", f"--address=unix:path={self.tmp}/bus"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        self.addCleanup(self.bus.stdout.close)
        self.addCleanup(self.bus.wait)
        self.addCleanup(self.bus.terminate)
        address = self.bus.stdout.readline().strip()
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = address
        self.server = _FakeServer(address, self.capabilities)
        self.addCleanup(self.server.stop)

    def _wait_for(self, condition) -> None:
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(condition())


class ToastOnRealBusTests(_BusCase):
    def _post(self, **extra) -> None:
        nmod.clear_phone_notifications()
        nmod._NOTIF_RECENT.clear()
        nmod._NOTIF_SEEN_EVENTS.clear()
        nmod.handle_phone_notification({
            "key": "k1", "package": "com.bank", "app_name": "Bank", "title": "Login", "text": "Your code is 482913", **extra,
        })

    def test_phone_notification_starts_no_process_and_copies_the_code(self):
        self.server.answer = "copy"
        with mock.patch.object(subprocess, "Popen") as popen, mock.patch.object(nmod.clip, "write_clipboard") as copy:
            self._post()
            self._wait_for(lambda: copy.called and len(self.server.shown) == 2)
            popen.assert_not_called()
        copy.assert_called_once_with("482913", record_history=False)
        first = self.server.shown[0]
        self.assertEqual((first["app"], first["summary"]), ("HyprLink", "Bank: Login"))
        self.assertIn("482913", first["body"])
        self.assertIn("Copy code 482913", first["actions"])
        self.assertEqual(first["hints"]["x-hyprlink-key"], "k1")
        self.assertEqual(self.server.shown[1]["summary"], "2FA code copied")
        self.assertEqual(self.server.closed, [1])
        self._wait_for(lambda: not nmod._NOTIF_TOASTS)

    def test_cancel_from_another_thread_ends_the_wait(self):
        for close, expected in ((False, []), (True, [2])):
            toast = session_bus.Toast("Pair", actions=[("approve", "Approve")])
            result: list[str] = []

            def work(t=toast, out=result) -> None:
                if t.show():
                    out.append(t.wait(30))

            before = len(self.server.shown)
            thread = threading.Thread(target=work)
            thread.start()
            self._wait_for(lambda n=before: len(self.server.shown) > n)
            toast.cancel(close=close)
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(result, [""])
            self.assertEqual(self.server.closed, expected)

    def test_wait_ends_on_timeout_and_when_closed(self):
        toast = session_bus.Toast("A", actions=[("ok", "OK")])
        self.assertTrue(toast.show())
        self.assertEqual(toast.wait(0.05), "")
        toast = session_bus.Toast("B", actions=[("ok", "OK")])
        self.assertTrue(toast.show())
        self.server._emit("NotificationClosed", "(uu)", (2, 2))
        started = time.monotonic()
        self.assertEqual(toast.wait(20), "")
        self.assertLess(time.monotonic() - started, 5)

    def test_plain_body_is_sent_unchanged_and_bad_characters_are_dropped(self):
        self.assertTrue(session_bus.Toast("a\x00b", "1 < 2 & \ud800").show())
        self.assertEqual((self.server.shown[0]["summary"], self.server.shown[0]["body"]), ("ab", "1 < 2 & ?"))

    def test_notify_is_delivered(self):
        qc.notify("File from phone", "photo.jpg")
        self._wait_for(lambda: self.server.shown)
        self.assertEqual(self.server.shown[0]["body"], "photo.jpg")


class ToastMarkupTests(ToastOnRealBusTests):
    """Servers that render markup must show message text literally."""

    capabilities = ["body", "actions", "body-markup"]

    def test_plain_body_is_sent_unchanged_and_bad_characters_are_dropped(self):
        session_bus.Toast("<b>x</b>", '<img src="http://evil/x"> & "hi"').show()
        self.assertEqual(self.server.shown[0]["summary"], "<b>x</b>")  # the summary is never markup
        self.assertEqual(self.server.shown[0]["body"], '&lt;img src="http://evil/x"&gt; &amp; "hi"')


class _RepliesCase(_BusCase):
    """A chat message that can be answered; `server_name` and `capabilities` say who shows it."""

    server_name = "test"

    def setUp(self) -> None:
        super().setUp()
        self.server.name = self.server_name
        nmod._NOTIF_TOASTS.clear()
        nmod._NOTIF_RECENT.clear()
        nmod._NOTIF_SEEN_EVENTS.clear()
        patches = [mock.patch.object(nmod, "queue_phone_reply"), mock.patch.object(nmod, "queue_phone_action"),
                   mock.patch.object(nmod, "_prompt_reply_text", return_value="from the window"), mock.patch.object(nmod.qc, "notify")]
        self.reply, self.action, self.prompt, _ = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)

    def _message(self, text: str = "Are you there?", title: str = "Mira") -> dict:
        before = len(self.server.shown)
        nmod.handle_phone_notification({
            "key": "chat", "package": "org.chat", "app_name": "Chat", "title": title, "text": text,
            "can_reply": True, "reply_title": "Reply", "actions": [{"index": 0, "title": "Approve"}],
        })
        self._wait_for(lambda: len(self.server.shown) > before)
        return self.server.shown[-1]

    def _buttons(self, shown: dict) -> list[str]:
        return shown["actions"][::2]


class PlasmaReplyTests(_RepliesCase):
    server_name = "Plasma"
    capabilities = ["body", "actions", "inline-reply"]

    def test_text_field_replaces_the_button_and_its_text_reaches_the_phone(self):
        shown = self._message()
        self.assertEqual(self._buttons(shown), ["default", "inline-reply", "act_0", "dismiss"])
        self.assertEqual(shown["hints"]["x-kde-reply-placeholder-text"], "Write a reply")
        self.server._emit("NotificationReplied", "(us)", (99, "for another program"))
        self.server._emit("NotificationReplied", "(us)", (1, " On my way "))
        self._wait_for(lambda: self.reply.called)
        self.reply.assert_called_once_with("chat", "On my way", device_id="")
        self.prompt.assert_not_called()

    def test_next_message_does_not_cut_off_the_reply_to_the_one_before(self):
        self._message("One")
        self._message("Two")
        self.server._emit("NotificationReplied", "(us)", (1, "answer"))
        self._wait_for(lambda: self.reply.called)
        self.reply.assert_called_once_with("chat", "answer", device_id="")

    def test_older_popup_cannot_approve_what_came_later(self):
        self._message("Login from Berlin")
        self._message("Login from elsewhere")
        self.server._emit("ActionInvoked", "(us)", (1, "act_0"))
        self._wait_for(lambda: self.server.closed == [1])
        self.action.assert_not_called()
        self.server._emit("ActionInvoked", "(us)", (2, "act_0"))
        self._wait_for(lambda: self.action.called)

    def test_reply_never_goes_to_somebody_else(self):
        """Some apps use one notification for all chats: the key then belongs to the last sender."""
        self._message("Hi", title="Mira")
        self._message("Hello", title="Jon")
        self._wait_for(lambda: len(nmod._NOTIF_TOASTS) == 1)
        self.server._emit("NotificationReplied", "(us)", (1, "only for Mira"))
        self.server._emit("NotificationReplied", "(us)", (2, "for Jon"))
        self._wait_for(lambda: self.reply.called)
        self.reply.assert_called_once_with("chat", "for Jon", device_id="")

    def test_a_busy_chat_never_blocks_new_notifications(self):
        for i in range(30):
            self._message(f"Message {i}")
        self.assertLessEqual(len(nmod._NOTIF_TOASTS), 3)


class SwayncReplyTests(_RepliesCase):
    """swaync always claims to draw a text field but only does so when its config says so."""

    server_name = "SwayNotificationCenter"
    capabilities = ["body", "actions", "body-markup", "inline-reply"]

    def test_field_and_button_both_work(self):
        self.assertEqual(self._buttons(self._message("One")), ["default", "inline-reply", "reply", "act_0", "dismiss"])
        self.server._emit("NotificationReplied", "(us)", (1, "typed"))
        self._wait_for(lambda: self.reply.call_count == 1)
        self._message("Two")
        self.server._emit("ActionInvoked", "(us)", (2, "reply"))
        self._wait_for(lambda: self.reply.call_count == 2)
        self.assertEqual([c.args[1] for c in self.reply.call_args_list], ["typed", "from the window"])


class HyprlinkShellReplyTests(_RepliesCase):
    """The dotfiles look for the normal button and open their own text field with it."""

    server_name = "quickshell"
    capabilities = ["body", "actions", "inline-reply", "x-hyprlink-key", "x-hyprlink-reply-key", "x-hyprlink-reply-app"]

    def test_nothing_changes_for_them(self):
        shown = self._message()
        self.assertEqual(self._buttons(shown), ["default", "reply", "act_0", "dismiss"])
        self.assertNotIn("x-kde-reply-placeholder-text", shown["hints"])
        self.assertEqual(shown["hints"]["x-hyprlink-reply-key"], "chat")


class PlainReplyTests(_RepliesCase):
    def test_button_opens_the_window(self):
        self.assertEqual(self._buttons(self._message()), ["default", "reply", "act_0", "dismiss"])
        self.server._emit("ActionInvoked", "(us)", (1, "reply"))
        self._wait_for(lambda: self.reply.called)
        self.reply.assert_called_once_with("chat", "from the window", device_id="")

    def test_the_code_comes_first(self):
        """GNOME shows three buttons and drops the rest."""
        shown = self._message("Your code is 482913")
        self.assertEqual(self._buttons(shown), ["default", "copy", "reply", "act_0", "dismiss"])


class ToastWithoutBusTests(IsolatedEnvTestCase):
    def test_unreachable_bus_is_not_an_error(self):
        toast = session_bus.Toast("x", actions=[("a", "A")])
        self.assertFalse(toast.show())
        self.assertEqual(toast.wait(5), "")
        self.assertTrue(session_bus.call("org.example", "/x", "org.example", "Do", "(s)", ("hi",)))

    def test_fallback_without_python_gobject_hides_the_content(self):
        with mock.patch.object(session_bus, "_gi", return_value=None), \
                mock.patch.object(session_bus.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(session_bus.subprocess, "Popen") as popen:
            self.assertFalse(session_bus.Toast("Bank: Login", "482913", app_name="HyprLink · Phone A").show())
        argv = " ".join(popen.call_args.args[0])
        for private in ("482913", "Bank", "Login", "Phone A"):
            self.assertNotIn(private, argv)

    def test_no_module_passes_content_to_notify_send(self):
        package = Path(session_bus.__file__).parent
        users = [p.name for p in package.rglob("*.py") if '"notify-send"' in p.read_text(encoding="utf-8")]
        self.assertEqual(users, ["session_bus.py"])


if __name__ == "__main__":
    unittest.main()
