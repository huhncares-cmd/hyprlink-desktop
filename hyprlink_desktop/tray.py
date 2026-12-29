"""Native Freedesktop StatusNotifierItem + DBusMenu tray icon for standalone desktops.

Uses GLib/Gio D-Bus directly (via `python-gobject`) with zero GTK3/AppIndicator conflicts.
Works across Waybar, Quickshell SystemTray, KDE Plasma, GNOME AppIndicator, and Swaybar.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from . import common as qc
from . import config
from . import desktop as desk
from . import i18n
from .i18n import tr
from . import security as sec
from . import updates
from .system import network
from .version import VERSION

logger = logging.getLogger(__name__)

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
  </interface>
</node>
"""


def _icon_dir() -> str:
    pkg_assets = Path(__file__).resolve().parent / "assets"
    if (pkg_assets / "hyprlink.svg").is_file():
        return str(pkg_assets)
    user_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    if (user_dir / "hyprlink.svg").is_file():
        return str(user_dir)
    return ""


def _launch_gui(*extra_args: str) -> None:
    exe = shutil.which("hyprlink")
    if exe:
        cmd = [exe, "gui", *extra_args]
    else:
        cmd = [sys.executable, "-m", "hyprlink_desktop", "--gui", *extra_args]
    env = qc.wayland_env()
    pkg_root = str(Path(__file__).resolve().parent.parent)
    existing_pp = env.get("PYTHONPATH", "")
    if pkg_root not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
    try:
        subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


class HyprLinkTray:
    """Exports StatusNotifierItem + DBusMenu on the user's session D-Bus."""

    def __init__(self, *, standalone_loop: bool = False) -> None:
        from gi.repository import Gio, GLib

        self.Gio = Gio
        self.GLib = GLib
        self._standalone = standalone_loop
        self._loop: Any = GLib.MainLoop()
        self._conn: Any = None
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._own_id = 0
        self._reg_ids: list[int] = []
        self._watch_id = 0
        self._revision = 1
        self._icon_path = _icon_dir()
        self._menu_items: list[tuple[int, dict[str, Any]]] = []
        self._last_summary = ""

    def _phone_summary(self) -> str:
        try:
            st = desk.phone_status()
            name = str(st.get("name") or "").strip()
            bat = int(st.get("battery", -1))
            charging = bool(st.get("charging"))
            if st.get("connected") and name:
                bat_str = " · " + (tr("{percent}, charging", percent=i18n.percent(bat)) if charging else i18n.percent(bat)) if bat >= 0 else ""
                return f"{name}{bat_str}"
        except Exception as exc:
            logger.debug("Tray phone status lookup failed: %s", exc)
        return tr("No phone connected")

    def _build_menu_items(self) -> list[tuple[int, dict[str, Any]]]:
        GLib = self.GLib
        summary = self._phone_summary()
        caps = config.capabilities()
        pending = len(sec.pending_pair_requests())

        def item(mid: int, label: str, *, enabled: bool = True, icon: str = "", toggle_state: int | None = None):
            props: dict[str, Any] = {
                "label": GLib.Variant("s", label),
                "enabled": GLib.Variant("b", enabled),
                "visible": GLib.Variant("b", True),
            }
            if icon:
                props["icon-name"] = GLib.Variant("s", icon)
            if toggle_state is not None:
                props["toggle-type"] = GLib.Variant("s", "checkmark")
                props["toggle-state"] = GLib.Variant("i", 1 if toggle_state else 0)
            return (mid, props)

        def sep(mid: int):
            return (mid, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)})

        has_paired = bool(sec.list_devices())
        rows: list[tuple[int, dict[str, Any]]] = [
            item(1, summary, enabled=False),
        ]
        if pending > 0:
            rows.append(item(2, tr("{name} wants to pair", name=tr("A phone")) if pending == 1 else tr("{n} phones want to pair", n=pending), icon="dialog-password"))
        if not desk.uinput_status()["ready"]:
            rows.append(item(3, tr("Allow mouse and keyboard control…"), icon="input-keyboard"))
        if network.bind_exposure(config.bind_host()) == "all":
            rows.append(item(4, tr("Connections allowed from all networks…"), icon="dialog-warning"))
        upd = updates.status()
        if upd["show_banner"]:
            label = tr("HyprLink {version} is available", version=upd["latest"])
            if upd["important"]:
                label += tr(", also update the phone app")
            rows.append(item(5, label, icon="software-update-available"))
        if has_paired and self._app_compat():
            rows.append(item(6, tr("The phone app is outdated"), icon="dialog-warning"))
        rows.extend([
            sep(10),
            item(11, tr("Open HyprLink"), icon="preferences-system"),
            item(24, tr("Pair phone…"), icon="security-high"),
        ])
        if has_paired:
            rows.extend([
                item(12, tr("Send file to phone…"), icon="mail-send"),
                item(13, tr("Send clipboard to phone"), icon="edit-paste"),
                item(14, tr("Show phone screen"), icon="phone"),
                item(15, tr("Ring phone"), icon="audio-volume-high"),
                sep(20),
                item(25, tr("Lock all phones"), icon="system-lock-screen"),
                item(23, tr("Show phone notifications"), toggle_state=1 if config.phone_notifications_enabled() else 0),
            ])
            if caps.get("ai_available"):
                rows.append(item(22, tr("Assistant"), toggle_state=1 if caps.get("ai") else 0))
        else:
            rows.append(item(14, tr("Show phone screen"), icon="phone"))
        rows.extend([
            sep(30),
            item(31, tr("Restart HyprLink"), icon="view-refresh"),
            item(32, tr("Turn off HyprLink"), icon="application-exit"),
            sep(33),
            item(34, tr("Version {version}", version=VERSION), enabled=False),
        ])
        return rows

    def _make_layout_tuple(self, parent_id: int) -> tuple[int, dict[str, Any], list[Any]]:
        GLib = self.GLib
        self._menu_items = self._build_menu_items()
        if parent_id != 0:
            for mid, props in self._menu_items:
                if mid == parent_id:
                    return (mid, props, [])
            return (parent_id, {}, [])
        children = [
            GLib.Variant("(ia{sv}av)", (mid, props, []))
            for mid, props in self._menu_items
        ]
        root_props = {"children-display": GLib.Variant("s", "submenu")}
        return (0, root_props, children)

    def _on_menu_action(self, item_id: int) -> None:
        def _bg() -> None:
            from . import server as srv

            if item_id in (2, 11):
                _launch_gui()
            elif item_id == 3:
                res = desk.setup_uinput_permission()
                qc.notify("HyprLink", res.get("message") or tr("Mouse and keyboard control is allowed"))
                self._bump_layout()
            elif item_id == 4:
                _launch_gui("--page=settings")
            elif item_id == 5:
                url = updates.status().get("url") or ""
                if url.startswith("https://github.com/"):
                    qc.run(["xdg-open", url], timeout=5)
            elif item_id == 6:
                _launch_gui("--page=overview")
            elif item_id == 12:
                _launch_gui("--send-file")
            elif item_id == 13:
                res = desk.phone_send_clipboard()
                qc.notify("HyprLink", res["action_message"])
            elif item_id == 14:
                res = desk.launch_scrcpy()
                if not res.get("ok"):
                    _launch_gui()
            elif item_id == 15:
                res = desk.phone_ping()
                qc.notify("HyprLink", res["action_message"])
            elif item_id == 24:
                sec.create_pairing_session()
                _launch_gui("--page=overview")
            elif item_id == 25:
                if self._standalone:
                    res = srv.local_api_post("/api/v1/vault/lock", {})
                    if not (isinstance(res, dict) and res.get("ok")):
                        sec.lock_all_vaults()
                else:
                    sec.lock_all_vaults()
                sec.audit("tray", "VAULT_LOCKED")
                qc.notify("HyprLink", tr("All phones are locked"))
            elif item_id == 22:
                config.set_ai_enabled(not config.ai_enabled())
                self._bump_layout()
            elif item_id == 23:
                config.set_module_enabled("notifications", not config.phone_notifications_enabled())
                self._bump_layout()
            elif item_id == 31 and srv.restart_here:
                srv.restart_here()
            elif item_id == 31:
                exe = shutil.which("hyprlink")
                cmd = [exe, "restart"] if exe else [sys.executable, "-m", "hyprlink_desktop", "--restart"]
                env = qc.wayland_env()
                pkg_root = str(Path(__file__).resolve().parent.parent)
                existing_pp = env.get("PYTHONPATH", "")
                if pkg_root not in existing_pp.split(os.pathsep):
                    env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
                try:
                    subprocess.Popen(
                        cmd,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError as exc:
                    logger.warning("Failed to spawn detached bridge restart: %s", exc)
            elif item_id == 32:
                srv.stop_daemon(disable=True)

        threading.Thread(target=_bg, daemon=True).start()

    def _bump_layout(self) -> None:
        if not self._conn:
            return
        self._revision += 1
        try:
            self._conn.emit_signal(
                None,
                "/MenuBar",
                "com.canonical.dbusmenu",
                "LayoutUpdated",
                self.GLib.Variant("(ui)", (self._revision, 0)),
            )
            self._conn.emit_signal(
                None,
                "/StatusNotifierItem",
                "org.kde.StatusNotifierItem",
                "NewToolTip",
                None,
            )
        except Exception as exc:
            logger.debug("Tray D-Bus signal emit failed: %s", exc)

    def _handle_sni_method(self, conn, sender, obj_path, iface, method, params, invocation) -> None:
        if method in ("Activate", "SecondaryActivate"):
            _launch_gui()
        invocation.return_value(None)

    def _handle_sni_prop(self, conn, sender, obj_path, iface, prop_name) -> Any:
        GLib = self.GLib
        if prop_name == "Category":
            return GLib.Variant("s", "Communications")
        if prop_name == "Id":
            return GLib.Variant("s", "hyprlink")
        if prop_name == "Title":
            return GLib.Variant("s", "HyprLink")
        if prop_name == "Status":
            return GLib.Variant("s", "Active")
        if prop_name == "WindowId":
            return GLib.Variant("i", 0)
        if prop_name == "IconName":
            return GLib.Variant("s", "hyprlink")
        if prop_name == "IconThemePath":
            return GLib.Variant("s", self._icon_path)
        if prop_name in ("IconPixmap", "OverlayIconPixmap", "AttentionIconPixmap"):
            return GLib.Variant("a(iiay)", [])
        if prop_name in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if prop_name == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("hyprlink", [], "HyprLink", self._phone_summary()))
        if prop_name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop_name == "Menu":
            return GLib.Variant("o", "/MenuBar")
        return None

    def _handle_menu_method(self, conn, sender, obj_path, iface, method, params, invocation) -> None:
        GLib = self.GLib
        try:
            if method == "GetLayout":
                parent_id = int(params.unpack()[0])
                layout = self._make_layout_tuple(parent_id)
                invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, layout)))
            elif method == "GetGroupProperties":
                ids = set(params.unpack()[0])
                self._menu_items = self._build_menu_items()
                out = [(mid, props) for mid, props in self._menu_items if not ids or mid in ids]
                invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
            elif method == "GetProperty":
                item_id, name = params.unpack()
                self._menu_items = self._build_menu_items()
                for mid, props in self._menu_items:
                    if mid == item_id and name in props:
                        invocation.return_value(GLib.Variant("(v)", (props[name],)))
                        return
                invocation.return_value(GLib.Variant("(v)", (GLib.Variant("s", ""),)))
            elif method == "Event":
                item_id, event_id, _data, _ts = params.unpack()
                if event_id == "clicked":
                    self._on_menu_action(int(item_id))
                invocation.return_value(None)
            elif method == "EventGroup":
                for item_id, event_id, _data, _ts in params.unpack()[0]:
                    if event_id == "clicked":
                        self._on_menu_action(int(item_id))
                invocation.return_value(GLib.Variant("(ai)", ([],)))
            elif method == "AboutToShow":
                self._revision += 1
                invocation.return_value(GLib.Variant("(b)", (True,)))
            elif method == "AboutToShowGroup":
                self._revision += 1
                ids = list(params.unpack()[0])
                invocation.return_value(GLib.Variant("(aiai)", (ids, [])))
            else:
                invocation.return_value(None)
        except Exception as exc:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(exc))

    def _handle_menu_prop(self, conn, sender, obj_path, iface, prop_name) -> Any:
        GLib = self.GLib
        if prop_name == "Version":
            return GLib.Variant("u", 3)
        if prop_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop_name == "Status":
            return GLib.Variant("s", "normal")
        if prop_name == "IconThemePath":
            return GLib.Variant("as", [self._icon_path] if self._icon_path else [])
        return None

    def _register_with_watcher(self) -> None:
        if not self._conn:
            return
        try:
            self._conn.call(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                "RegisterStatusNotifierItem",
                self.GLib.Variant("(s)", (self._bus_name,)),
                None,
                self.Gio.DBusCallFlags.NONE,
                2000,
                None,
                None,
            )
        except Exception as exc:
            logger.debug("StatusNotifierWatcher registration failed: %s", exc)

    def _app_compat(self) -> list[dict]:
        names = {d["device_id"]: d.get("name", "") for d in sec.list_devices()}
        return updates.app_compat_warnings(desk.phone_app_versions(), names)

    def _periodic_refresh(self) -> bool:
        try:
            updates.maybe_check_async()  # no-op unless enabled and the 24 h cache is stale
            upd = updates.status()
            summary = (i18n.pc_language(), self._phone_summary(), upd["show_banner"], upd["latest"], bool(self._app_compat()))
            if summary != self._last_summary:
                self._last_summary = summary
                self._bump_layout()
        except Exception as exc:
            logger.debug("Tray periodic refresh failed: %s", exc)
        return True

    def run(self) -> None:
        Gio = self.Gio
        GLib = self.GLib
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception as exc:
            logger.warning("Tray could not connect to session D-Bus: %s", exc)
            return

        sni_node = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        menu_node = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML)

        self._reg_ids.append(
            self._conn.register_object(
                "/StatusNotifierItem",
                sni_node.interfaces[0],
                self._handle_sni_method,
                self._handle_sni_prop,
                None,
            )
        )
        self._reg_ids.append(
            self._conn.register_object(
                "/MenuBar",
                menu_node.interfaces[0],
                self._handle_menu_method,
                self._handle_menu_prop,
                None,
            )
        )

        self._own_id = Gio.bus_own_name_on_connection(
            self._conn,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            lambda *_a: self._register_with_watcher(),
            None,
        )

        self._watch_id = Gio.bus_watch_name_on_connection(
            self._conn,
            "org.kde.StatusNotifierWatcher",
            Gio.BusNameWatcherFlags.NONE,
            lambda *_a: self._register_with_watcher(),
            None,
        )

        GLib.timeout_add_seconds(5, self._periodic_refresh)
        try:
            self._loop.run()
        finally:
            self.stop()

    def stop(self) -> None:
        try:
            if self._loop and self._loop.is_running():
                self._loop.quit()
        except Exception as exc:
            logger.debug("Tray loop quit failed: %s", exc)
        if self._watch_id:
            try:
                self.Gio.bus_unwatch_name(self._watch_id)
            except Exception:
                pass
            self._watch_id = 0
        if self._own_id:
            try:
                self.Gio.bus_unown_name(self._own_id)
            except Exception:
                pass
            self._own_id = 0
        if self._conn:
            for rid in self._reg_ids:
                try:
                    self._conn.unregister_object(rid)
                except Exception:
                    pass
            self._reg_ids.clear()


def start_tray_background() -> HyprLinkTray | None:
    """Starts the StatusNotifierItem tray icon in a daemon thread (fails gracefully if D-Bus/GI unavailable)."""
    try:
        tray = HyprLinkTray()
    except Exception as exc:
        logger.debug("System tray unavailable: %s", exc)
        return None
    threading.Thread(target=tray.run, name="hyprlink-tray", daemon=True).start()
    return tray


def run_tray() -> int:
    try:
        HyprLinkTray(standalone_loop=True).run()
        return 0
    except Exception as exc:
        print(f"HyprLink tray failed: {exc}", file=sys.stderr)
        return 1
