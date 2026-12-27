"""Private data for other desktop programs goes over the D-Bus session bus, never through argv.

Every local user can read the arguments of every process in /proc/<pid>/cmdline. Phone
notifications carry messages and 2FA codes, so they must not be passed to `notify-send`
or `kdeconnect-cli` as arguments. The session bus is only reachable for the desktop user.
"""

from __future__ import annotations

import html
import logging
import shutil
import subprocess
import threading

from . import common as qc
from .i18n import tr_pc

logger = logging.getLogger(__name__)

_NOTIFY_NAME = "org.freedesktop.Notifications"
_NOTIFY_PATH = "/org/freedesktop/Notifications"
_URGENCY = {"low": 0, "normal": 1, "critical": 2}
REPLY = "reply"
_INLINE_REPLY = "inline-reply"  # action and capability of KDE Plasma and swaync, not in the specification
CALL_TIMEOUT_MS = 3000


def _gi():
    """(Gio, GLib), or None when python-gobject is not installed."""
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        return None
    return Gio, GLib


def _connect(Gio):
    # A private connection: unlike the shared one from bus_get_sync() it never ends the
    # process when the bus goes away, and closing it drops all signal subscriptions.
    flags = Gio.DBusConnectionFlags
    return Gio.DBusConnection.new_for_address_sync(
        qc.wayland_env()["DBUS_SESSION_BUS_ADDRESS"],
        flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION,
        None,
        None,
    )


def _text(raw) -> str:
    """D-Bus strings must be valid UTF-8 without NUL."""
    return str(raw or "").replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def call(name: str, path: str, interface: str, method: str, signature: str, args: tuple) -> str:
    """Calls one method on the session bus. Returns "" on success, otherwise the error text."""
    gi = _gi()
    if gi is None:
        return "python-gobject is not installed"
    Gio, GLib = gi
    if not GLib.Variant.is_object_path(path):
        return "Invalid device ID"
    try:
        conn = _connect(Gio)
        try:
            conn.call_sync(name, path, interface, method, GLib.Variant(signature, args), None,
                           Gio.DBusCallFlags.NONE, CALL_TIMEOUT_MS, None)
        finally:
            conn.close_sync(None)
    except GLib.Error as exc:
        return exc.message or f"{method} failed"
    return ""


def _notify_without_content() -> None:
    """Fallback without python-gobject: says that something arrived, but not what."""
    if shutil.which("notify-send"):
        subprocess.Popen(
            ["notify-send", "-a", "HyprLink", "--", "HyprLink", "New notification. Install python-gobject to see its content."],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=qc.wayland_env(),
        )


class Toast:
    """One desktop notification, optionally with buttons.

    A button with the id REPLY becomes a text field where the server can draw one. `wait()` then
    returns REPLY and the text is in `reply_text`; it is empty when only a button was clicked.

    `show()` and `wait()` must run in the same thread. `cancel()` may be called from any thread.
    """

    def __init__(
        self,
        summary: str,
        body: str = "",
        *,
        app_name: str = "HyprLink",
        icon: str = "",
        urgency: str = "normal",
        actions: list[tuple[str, str]] | None = None,
        hints: dict[str, str] | None = None,
    ) -> None:
        self.summary = _text(summary)
        self.body = _text(body)
        self.app_name = _text(app_name)
        self.icon = icon
        self.urgency = urgency
        self.actions = [(_text(k), _text(label)) for k, label in actions or []]
        self.hints = {k: _text(v) for k, v in (hints or {}).items()}
        self.inline_reply = False
        self.reply_text = ""
        self._lock = threading.Lock()
        self._conn = None
        self._context = None
        self._id = 0
        self._cancelled = False
        self._close_on_cancel = False
        self._finished = False
        self._events: list[tuple[str, str]] = []  # button, typed text

    def _call(self, method: str, params=None):
        Gio, _ = _gi()
        return self._conn.call_sync(_NOTIFY_NAME, _NOTIFY_PATH, _NOTIFY_NAME, method, params, None,
                                    Gio.DBusCallFlags.NONE, CALL_TIMEOUT_MS, None)

    def _offer_text_field(self, capabilities: list[str]) -> None:
        """Turns the reply button into a text field inside the notification, where that works."""
        label = dict(self.actions).get(REPLY)
        # hyprlink-shell has a text field of its own behind the normal button.
        if label is None or _INLINE_REPLY not in capabilities or "x-hyprlink-reply-key" in capabilities:
            return
        self.inline_reply = True
        self.hints["x-kde-reply-placeholder-text"] = tr_pc("Your reply")
        try:
            always_drawn = self._call("GetServerInformation").unpack()[0] == "Plasma"
        except _gi()[1].Error:
            always_drawn = False
        # swaync only draws the field when its config says so, and does not tell. The button stays
        # there as well, otherwise there might be no way to reply.
        replies = [(_INLINE_REPLY, label)] if always_drawn else [(_INLINE_REPLY, label), (REPLY, label)]
        at = self.actions.index((REPLY, label))
        self.actions[at:at + 1] = replies

    def show(self) -> bool:
        """Sends the notification. Without buttons nothing else needs to be done."""
        gi = _gi()
        if gi is None:
            logger.warning("python-gobject is missing: notifications are shown without their content")
            _notify_without_content()
            return False
        Gio, GLib = gi
        if self.actions:
            # Signals are delivered to the context that is the thread default while subscribing.
            self._context = GLib.MainContext.new()
            self._context.push_thread_default()
        try:
            self._conn = _connect(Gio)
            if self.actions:
                self._conn.signal_subscribe(_NOTIFY_NAME, _NOTIFY_NAME, None, _NOTIFY_PATH, None,
                                            Gio.DBusSignalFlags.NONE, self._on_signal)
            capabilities = self._call("GetCapabilities").unpack()[0]
            self._offer_text_field(capabilities)
            body = self.body
            if "body-markup" in capabilities:
                body = html.escape(body, quote=False)
            hints = {k: GLib.Variant("s", v) for k, v in self.hints.items()}
            hints["urgency"] = GLib.Variant("y", _URGENCY[self.urgency])
            flat = [part for action in self.actions for part in action]
            self._id = self._call("Notify", GLib.Variant(
                "(susssasa{sv}i)", (self.app_name, 0, self.icon, self.summary, body, flat, hints, -1)
            )).unpack()[0]
        except GLib.Error as exc:
            logger.debug("Desktop notification failed: %s", exc.message)
            self._release()
            return False
        finally:
            if self._context is not None:
                self._context.pop_thread_default()
        if not self.actions:
            self._release()
        return True

    def _on_signal(self, _conn, _sender, _path, _interface, signal, params, *_user) -> None:
        values = params.unpack()
        # Some servers send these to everyone. What was replied to other programs is not kept.
        if not values or values[0] != self._id:
            return
        if signal == "NotificationReplied":
            self._events.append((REPLY, str(values[1])))
        elif signal == "ActionInvoked":
            self._events.append((REPLY if values[1] == _INLINE_REPLY else str(values[1]), ""))
        elif signal == "NotificationClosed":
            self._events.append(("", ""))

    def wait(self, timeout: float) -> str:
        """The id of the chosen button, or "" if the notification was closed, timed out or was cancelled."""
        if self._conn is None or self._context is None:
            return ""
        _, GLib = _gi()
        expired: list[bool] = []
        timer = GLib.timeout_source_new(int(timeout * 1000))
        timer.set_callback(lambda *_: expired.append(True) or False)
        timer.attach(self._context)
        chosen = ""
        try:
            while not self._events and not expired and not self._cancelled:
                self._context.iteration(True)
            if self._events:
                chosen, self.reply_text = self._events[0]
            if chosen or (self._cancelled and self._close_on_cancel):
                try:
                    self._call("CloseNotification", GLib.Variant("(u)", (self._id,)))
                except GLib.Error:
                    pass  # Already gone: most servers close it themselves after a click.
        finally:
            timer.destroy()
            self._release()
        return chosen

    def cancel(self, *, close: bool = False) -> None:
        """Stops waiting for a button; with `close` the notification also disappears."""
        with self._lock:
            if self._finished:
                return
            self._close_on_cancel = close
            self._cancelled = True
            if self._context is not None:
                self._context.wakeup()

    def _release(self) -> None:
        with self._lock:
            self._finished = True
            conn, self._conn = self._conn, None
        if conn is not None:
            _, GLib = _gi()
            try:
                conn.close_sync(None)
            except GLib.Error:
                pass
