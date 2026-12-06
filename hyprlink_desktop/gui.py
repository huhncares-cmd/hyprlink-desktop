"""Native GTK4 + Libadwaita desktop GUI for HyprLink (`hyprlink gui`)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from . import config
from . import desktop as desk
from . import security as sec
from . import server as srv
from .version import VERSION

APP_ID = "dev.matjeschk.hyprlink.desktop"

_CUSTOM_CSS = """
window {
    background-color: #101216;
}
.hypr-accent-pill {
    background-color: alpha(#7aa2f7, 0.16);
    color: #7aa2f7;
    border-radius: 999px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 12px;
}
.hypr-offline-pill {
    background-color: alpha(#f7768e, 0.16);
    color: #f7768e;
    border-radius: 999px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 12px;
}
.hypr-code {
    font-family: monospace;
    font-size: 26px;
    font-weight: 800;
    letter-spacing: 3px;
    color: #f2f4f8;
}
.hypr-mono {
    font-family: monospace;
    font-size: 12px;
}
.hypr-pair-card {
    background-color: alpha(#e0af68, 0.12);
    border: 1px solid alpha(#e0af68, 0.45);
    border-radius: 14px;
    padding: 14px;
}
"""


def _ago(ts: float | int) -> str:
    if not ts:
        return "Never used"
    delta = max(0, int(time.time() - float(ts)))
    if delta < 120:
        return "Just now"
    if delta < 3600:
        return f"{delta // 60} min ago"
    if delta < 86400:
        return f"{delta // 3600} h ago"
    return f"{delta // 86400} d ago"


def run_gui(open_send_file: bool = False) -> int:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gio, GLib, Gtk
    except Exception as exc:
        raise SystemExit(
            f"GTK4/Libadwaita is required for `hyprlink gui`: {exc}\n"
            "Install `gtk4`, `libadwaita`, and `python-gobject`."
        )

    class HyprLinkWindow(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application):
            super().__init__(application=app, title="HyprLink", default_width=620, default_height=740)
            self.set_size_request(480, 560)
            self._busy_refresh = False
            self._syncing_switches = False
            self._last_info: dict = {}

            self.toast_overlay = Adw.ToastOverlay()
            self.set_content(self.toast_overlay)

            toolbar_view = Adw.ToolbarView()
            self.toast_overlay.set_child(toolbar_view)

            # Header bar with ViewSwitcher and Daemon toggle
            header = Adw.HeaderBar()
            toolbar_view.add_top_bar(header)

            self.stack = Adw.ViewStack()
            toolbar_view.set_content(self.stack)

            switcher = Adw.ViewSwitcher()
            switcher.set_stack(self.stack)
            switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
            header.set_title_widget(switcher)

            self.status_pill = Gtk.Label(label="Checking…")
            self.status_pill.add_css_class("hypr-accent-pill")
            header.pack_start(self.status_pill)

            self.daemon_switch = Gtk.Switch()
            self.daemon_switch.set_valign(Gtk.Align.CENTER)
            self.daemon_switch.set_tooltip_text("Start or stop HyprLink bridge")
            self.daemon_switch.connect("state-set", self._on_daemon_toggled)
            header.pack_end(self.daemon_switch)

            # Pages
            self._build_device_page()
            self._build_clipboard_page()
            self._build_settings_page()

            self._refresh_async()
            GLib.timeout_add(2500, self._poll_tick)

        def _toast(self, message: str) -> None:
            self.toast_overlay.add_toast(Adw.Toast.new(message))

        # ------------------------------------------------------------------
        # Page 1: Device & Connection
        # ------------------------------------------------------------------
        def _build_device_page(self) -> None:
            page = Adw.PreferencesPage()
            self.stack.add_titled_with_icon(page, "device", "Device", "phone-symbolic")

            # Pending pairing requests container (hidden when empty)
            self.pair_group = Adw.PreferencesGroup(title="Pairing Requests")
            self.pair_group.set_visible(False)
            self.pair_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            self.pair_group.add(self.pair_box)
            page.add(self.pair_group)

            # Connected Phone status
            phone_group = Adw.PreferencesGroup(title="Connected Phone")
            page.add(phone_group)

            self.phone_row = Adw.ActionRow(title="Smartphone", subtitle="Checking connection…")
            self.phone_row.add_prefix(Gtk.Image.new_from_icon_name("phone-symbolic"))
            self.battery_label = Gtk.Label(label="")
            self.battery_label.add_css_class("dim-label")
            self.battery_label.add_css_class("hypr-mono")
            self.phone_row.add_suffix(self.battery_label)
            phone_group.add(self.phone_row)

            # Quick actions row (4 buttons)
            actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            actions_box.set_margin_top(10)
            actions_box.set_homogeneous(True)

            for icon_name, label, cb in (
                ("edit-paste-symbolic", "Clipboard", self._on_send_clipboard),
                ("document-send-symbolic", "Send File", self._on_send_file),
                ("video-display-symbolic", "Phone Screen", self._on_scrcpy),
                ("audio-volume-high-symbolic", "Ring", self._on_ping),
            ):
                btn = Gtk.Button()
                inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                inner.set_margin_top(6)
                inner.set_margin_bottom(6)
                inner.append(Gtk.Image.new_from_icon_name(icon_name))
                lbl = Gtk.Label(label=label)
                lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
                inner.append(lbl)
                btn.set_child(inner)
                btn.connect("clicked", cb)
                actions_box.append(btn)

            phone_group.add(actions_box)

            # Paired devices
            self.devices_group = Adw.PreferencesGroup(
                title="Paired Devices",
                description="Hardware-backed EC P-256 vault keys approved on this desktop.",
            )
            page.add(self.devices_group)
            self._device_rows: list[Gtk.Widget] = []

            # Connection info
            conn_group = Adw.PreferencesGroup(title="Connection &amp; TLS Pinning")
            page.add(conn_group)

            self.url_row = Adw.ActionRow(title="Bridge URL", subtitle="—")
            self.url_row.set_subtitle_selectable(True)
            conn_group.add(self.url_row)

            self.fp_row = Adw.ActionRow(title="TLS SHA-256 Fingerprint", subtitle="—")
            self.fp_row.set_subtitle_selectable(True)
            copy_fp_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
            copy_fp_btn.set_valign(Gtk.Align.CENTER)
            copy_fp_btn.set_tooltip_text("Copy TLS fingerprint")
            copy_fp_btn.connect("clicked", self._on_copy_fingerprint)
            self.fp_row.add_suffix(copy_fp_btn)
            conn_group.add(self.fp_row)

        # ------------------------------------------------------------------
        # Page 2: Clipboard History
        # ------------------------------------------------------------------
        def _build_clipboard_page(self) -> None:
            page = Adw.PreferencesPage()
            self.stack.add_titled_with_icon(page, "clipboard", "Clipboard", "edit-paste-symbolic")

            self.clip_group = Adw.PreferencesGroup(
                title="Desktop Clipboard History",
                description="Click an entry to copy it and push it to your phone.",
            )
            clear_btn = Gtk.Button(label="Clear unpinned")
            clear_btn.set_valign(Gtk.Align.CENTER)
            clear_btn.connect("clicked", self._on_clear_clipboard)
            self.clip_group.set_header_suffix(clear_btn)
            page.add(self.clip_group)
            self._clip_rows: list[Gtk.Widget] = []

        # ------------------------------------------------------------------
        # Page 3: Settings
        # ------------------------------------------------------------------
        def _build_settings_page(self) -> None:
            page = Adw.PreferencesPage()
            self.stack.add_titled_with_icon(page, "settings", "Settings", "emblem-system-symbolic")

            # Hyprland & General
            gen_group = Adw.PreferencesGroup(title="Desktop Integration")
            page.add(gen_group)

            self.mode_row = Adw.ComboRow(
                title="Hyprland Dispatcher Mode",
                subtitle="Auto-detects Hyprland 0.55+ Lua configs vs classic hyprland.conf",
            )
            self.mode_row.set_model(Gtk.StringList.new(["Auto", "Lua (hl.dsp)", "Classic (hyprctl)"]))
            mode_val = config.hyprland_mode()
            self.mode_row.set_selected({"auto": 0, "lua": 1, "classic": 2}.get(mode_val, 0))
            self.mode_row.connect("notify::selected", self._on_mode_changed)
            gen_group.add(self.mode_row)

            self.ai_switch_row = Adw.SwitchRow(
                title="AI Assistant Tab on Phone",
                subtitle="Disabled by default when no external AI backend is configured",
            )
            self.ai_switch_row.connect("notify::active", self._on_ai_toggled)
            gen_group.add(self.ai_switch_row)

            # Security
            sec_group = Adw.PreferencesGroup(
                title="Security",
                description="Invalidate active tokens or remove all trusted phones.",
            )
            page.add(sec_group)

            logout_row = Adw.ActionRow(
                title="Sign out all sessions",
                subtitle="Rotates the HMAC signing key immediately",
            )
            logout_btn = Gtk.Button(label="Sign out all")
            logout_btn.set_valign(Gtk.Align.CENTER)
            logout_btn.add_css_class("destructive-action")
            logout_btn.connect("clicked", self._on_logout_all)
            logout_row.add_suffix(logout_btn)
            sec_group.add(logout_row)

            revoke_row = Adw.ActionRow(
                title="Revoke all paired devices",
                subtitle="Requires approving a new 6-digit pairing code on the desktop",
            )
            revoke_btn = Gtk.Button(label="Revoke all")
            revoke_btn.set_valign(Gtk.Align.CENTER)
            revoke_btn.add_css_class("destructive-action")
            revoke_btn.connect("clicked", self._on_revoke_all)
            revoke_row.add_suffix(revoke_btn)
            sec_group.add(revoke_row)

            # About
            about_group = Adw.PreferencesGroup(title="About")
            page.add(about_group)
            about_group.add(Adw.ActionRow(title="HyprLink Desktop", subtitle=f"Version {VERSION} · Local HTTPS/TLS Bridge"))

        # ------------------------------------------------------------------
        # Background polling & UI update
        # ------------------------------------------------------------------
        def _poll_tick(self) -> bool:
            self._refresh_async()
            return True

        def _refresh_async(self) -> None:
            if self._busy_refresh:
                return
            self._busy_refresh = True

            def worker() -> None:
                try:
                    data = {
                        "phone": desk.phone_status(),
                        "bridge": srv.bridge_info(),
                        "pair_requests": sec.pending_pair_requests(),
                        "devices": sec.list_devices(),
                        "clipboard": desk.clipboard_history()[:15],
                    }
                    GLib.idle_add(self._apply_state, data)
                finally:
                    self._busy_refresh = False

            threading.Thread(target=worker, daemon=True).start()

        def _apply_state(self, data: dict) -> bool:
            self._last_info = data
            bridge = data.get("bridge") or {}
            phone = data.get("phone") or {}
            running = bool(bridge.get("running"))

            self._syncing_switches = True
            try:
                self.daemon_switch.set_active(running)
                self.daemon_switch.set_state(running)

                self.status_pill.set_text("Running" if running else "Stopped")
                self.status_pill.remove_css_class("hypr-accent-pill")
                self.status_pill.remove_css_class("hypr-offline-pill")
                self.status_pill.add_css_class("hypr-accent-pill" if running else "hypr-offline-pill")

                # Phone status
                esc = GLib.markup_escape_text
                connected = bool(phone.get("connected"))
                self.phone_row.set_title(esc(str(phone.get("name") or "Smartphone")))
                if connected:
                    ctype = str(phone.get("connection_type") or "Connected")
                    ip = str(phone.get("ip") or "")
                    self.phone_row.set_subtitle(esc(f"{ctype} · {ip}" if ip else ctype))
                else:
                    self.phone_row.set_subtitle("Not connected")
                bat = phone.get("battery", -1)
                if isinstance(bat, int) and bat >= 0:
                    chg = "⚡ " if phone.get("charging") else ""
                    self.battery_label.set_text(f"{chg}{bat}%")
                else:
                    self.battery_label.set_text("")

                # Connection details
                ips = bridge.get("lan_ips") or []
                port = bridge.get("port", 8765)
                self.url_row.set_subtitle(", ".join(f"https://{ip}:{port}" for ip in ips) or str(bridge.get("base_url") or "—"))
                fp = str(bridge.get("cert_sha256") or "—")
                self.fp_row.set_subtitle(fp[:47] + "…" if len(fp) > 48 else fp)

                # AI toggle row
                ai_avail = bool(phone.get("ai_available"))
                ai_on = bool(phone.get("ai_enabled"))
                self.ai_switch_row.set_sensitive(ai_avail)
                self.ai_switch_row.set_active(ai_on)
                if ai_avail:
                    self.ai_switch_row.set_subtitle("Visible in the HyprLink app" if ai_on else "Hidden in the HyprLink app")
                else:
                    self.ai_switch_row.set_subtitle("Disabled (configure an AI hook in ~/.config/hyprlink/config.json to enable)")
            finally:
                self._syncing_switches = False

            # Pending pairing requests
            reqs = data.get("pair_requests") or []
            child = self.pair_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.pair_box.remove(child)
                child = nxt
            self.pair_group.set_visible(bool(reqs))
            for req in reqs:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                card.add_css_class("hypr-pair-card")
                hdr = Gtk.Label(label=f"{req.get('name', 'Smartphone')} wants to pair")
                hdr.set_xalign(0)
                hdr.add_css_class("heading")
                code_lbl = Gtk.Label(label=str(req.get("code") or ""))
                code_lbl.add_css_class("hypr-code")
                hint = Gtk.Label(label="Approve only if this code matches the HyprLink Android app.")
                hint.add_css_class("dim-label")
                hint.set_wrap(True)
                btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                btn_row.set_homogeneous(True)
                deny_btn = Gtk.Button(label="Deny")
                approve_btn = Gtk.Button(label="Approve")
                approve_btn.add_css_class("suggested-action")
                rid = str(req.get("id") or "")
                deny_btn.connect("clicked", lambda _b, r=rid: self._decide_pair(r, False))
                approve_btn.connect("clicked", lambda _b, r=rid: self._decide_pair(r, True))
                btn_row.append(deny_btn)
                btn_row.append(approve_btn)
                card.append(hdr)
                card.append(code_lbl)
                card.append(hint)
                card.append(btn_row)
                self.pair_box.append(card)

            # Paired devices
            for old in self._device_rows:
                self.devices_group.remove(old)
            self._device_rows.clear()
            devices = data.get("devices") or []
            if not devices:
                empty_row = Adw.ActionRow(title="No paired devices yet", subtitle="Unlock the vault in the Android app to start pairing.")
                self.devices_group.add(empty_row)
                self._device_rows.append(empty_row)
            else:
                for dev in devices:
                    did = str(dev.get("device_id") or "")
                    row = Adw.ActionRow(
                        title=GLib.markup_escape_text(str(dev.get("name") or "Smartphone")),
                        subtitle=GLib.markup_escape_text(f"Paired · {_ago(dev.get('last_used') or 0)}"),
                    )
                    row.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
                    del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
                    del_btn.set_valign(Gtk.Align.CENTER)
                    del_btn.set_tooltip_text("Unpair device")
                    del_btn.add_css_class("flat")
                    del_btn.connect("clicked", lambda _b, d=did: self._revoke_device(d))
                    row.add_suffix(del_btn)
                    self.devices_group.add(row)
                    self._device_rows.append(row)

            # Clipboard list
            for old in self._clip_rows:
                self.clip_group.remove(old)
            self._clip_rows.clear()
            clips = data.get("clipboard") or []
            if not clips:
                empty = Adw.ActionRow(title="Clipboard history is empty")
                self.clip_group.add(empty)
                self._clip_rows.append(empty)
            else:
                for entry in clips:
                    eid = str(entry.get("id") or "")
                    kind = str(entry.get("kind") or "text")
                    raw_text = str(entry.get("filename") or entry.get("text") or "").replace("\n", " ").strip()
                    title = raw_text[:68] + ("…" if len(raw_text) > 68 else "")
                    pinned = bool(entry.get("pinned"))
                    row = Adw.ActionRow(
                        title=GLib.markup_escape_text(title or "(empty)"),
                        subtitle=GLib.markup_escape_text(f"{'Pinned · ' if pinned else ''}{kind.capitalize()} · {entry.get('time', '')}"),
                    )
                    row.set_activatable(True)
                    if kind == "text":
                        row.connect("activated", lambda _r, t=str(entry.get("text") or ""): self._push_clip_entry(t))
                    pin_btn = Gtk.Button.new_from_icon_name("view-pin-symbolic")
                    pin_btn.set_valign(Gtk.Align.CENTER)
                    pin_btn.add_css_class("flat")
                    pin_btn.set_tooltip_text("Unpin" if pinned else "Pin")
                    pin_btn.connect("clicked", lambda _b, i=eid: self._clip_action("pin", i))
                    rm_btn = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
                    rm_btn.set_valign(Gtk.Align.CENTER)
                    rm_btn.add_css_class("flat")
                    rm_btn.set_tooltip_text("Delete")
                    rm_btn.connect("clicked", lambda _b, i=eid: self._clip_action("delete", i))
                    row.add_suffix(pin_btn)
                    row.add_suffix(rm_btn)
                    self.clip_group.add(row)
                    self._clip_rows.append(row)

            return False

        # ------------------------------------------------------------------
        # Actions
        # ------------------------------------------------------------------
        def _run_bg(self, fn, toast_text: str = "") -> None:
            def work() -> None:
                res = fn()
                msg = toast_text
                if isinstance(res, dict):
                    msg = str(res.get("action_message") or res.get("error") or toast_text)
                if msg:
                    GLib.idle_add(self._toast, msg)
                self._refresh_async()

            threading.Thread(target=work, daemon=True).start()

        def _on_daemon_toggled(self, switch, state: bool) -> bool:
            if self._syncing_switches:
                return False
            self._run_bg(
                lambda: srv.start_daemon(force=True) if state else srv.stop_daemon(disable=True),
                "HyprLink daemon started" if state else "HyprLink daemon stopped",
            )
            return False

        def _on_send_clipboard(self, _btn) -> None:
            self._run_bg(desk.phone_send_clipboard)

        def _on_send_file(self, _btn) -> None:
            dialog = Gtk.FileDialog(title="Send File to Phone")
            dialog.open(self, None, self._on_file_picked)

        def _on_file_picked(self, dialog, result) -> None:
            try:
                gfile = dialog.open_finish(result)
            except Exception:
                return
            if gfile and gfile.get_path():
                path = gfile.get_path()
                self._run_bg(lambda: desk.phone_share_file(path))

        def _on_scrcpy(self, _btn) -> None:
            self._run_bg(lambda: desk.launch_scrcpy())

        def _on_ping(self, _btn) -> None:
            self._run_bg(desk.phone_ping)

        def _on_copy_fingerprint(self, _btn) -> None:
            fp = str((self._last_info.get("bridge") or {}).get("cert_sha256") or "")
            if not fp:
                return
            display = Gdk.Display.get_default()
            if display:
                display.get_clipboard().set(fp)
            desk.write_clipboard(fp)
            self._toast("TLS fingerprint copied")

        def _decide_pair(self, request_id: str, approve: bool) -> None:
            def work():
                res = sec.decide_pair_request(request_id, approve=approve)
                sec.audit("desktop-gui", "PAIR_APPROVED" if approve else "PAIR_DENIED", request_id)
                return {"action_message": "Device paired" if approve else "Pairing denied"} if res.get("ok") else res

            self._run_bg(work)

        def _revoke_device(self, device_id: str) -> None:
            self._run_bg(lambda: (sec.revoke_devices(device_id), {"action_message": "Device unpaired"})[1])

        def _push_clip_entry(self, text: str) -> None:
            def work():
                desk.write_clipboard(text)
                return desk.phone_send_clipboard()

            self._run_bg(work)

        def _clip_action(self, action: str, entry_id: str) -> None:
            self._run_bg(lambda: (desk.clipboard_action(action, entry_id), {"action_message": ""})[1])

        def _on_clear_clipboard(self, _btn) -> None:
            self._run_bg(lambda: (desk.clipboard_action("clear"), {"action_message": "Clipboard cleared"})[1])

        def _on_mode_changed(self, row, _pspec) -> None:
            if self._syncing_switches:
                return
            mode = ["auto", "lua", "classic"][row.get_selected()]
            config.save_user_config({"hyprland_mode": mode})
            self._toast(f"Hyprland mode set to {mode}")

        def _on_ai_toggled(self, row, _pspec) -> None:
            if self._syncing_switches:
                return
            active = row.get_active()
            self._run_bg(
                lambda: (config.set_ai_enabled(active), {"action_message": "AI tab enabled" if active else "AI tab hidden"})[1]
            )

        def _on_logout_all(self, _btn) -> None:
            self._run_bg(lambda: (sec.rotate_secret(), {"action_message": "All sessions signed out"})[1])

        def _on_revoke_all(self, _btn) -> None:
            self._run_bg(lambda: (sec.revoke_devices(), {"action_message": "All paired devices revoked"})[1])

    class HyprLinkApp(Adw.Application):
        def __init__(self):
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)

        def do_activate(self):
            style = Adw.StyleManager.get_default()
            style.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            provider = Gtk.CssProvider()
            provider.load_from_data(_CUSTOM_CSS.encode("utf-8"))
            display = Gdk.Display.get_default()
            if display:
                Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

            win = self.props.active_window
            if not win:
                win = HyprLinkWindow(self)
            win.present()

    app = HyprLinkApp()
    return app.run(None)
