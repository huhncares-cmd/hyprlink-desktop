"""Native GTK4 + Libadwaita desktop companion app (`hyprlink gui`).

Provides a complete standalone desktop interface for HyprLink:
- Overview: live phone status, battery, quick actions, recent mirrored phone
  notifications, pairing approval, paired devices, and TLS SHA-256 fingerprint.
- Clipboard: searchable shared clipboard history with 1-click copy/push, pin, delete.
- Assistant: native desktop AI chat sharing sessions & models with the configured
  AI backend (or clear setup guidance when AI is disabled in standalone mode).
- Settings: daemon control, System Tray toggle, Hyprland mode, AI phone tab toggle,
  and session/device security controls.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import common as qc
from . import config
from . import desktop as desk
from . import security as sec
from . import server as srv
from .version import VERSION

APP_ID = "dev.matjeschk.hyprlink.desktop"

_CUSTOM_CSS = """
window {
    background-color: #101216;
    color: #f2f4f8;
}
headerbar {
    background-color: #14171d;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.hl-pill-ok {
    background-color: rgba(115, 218, 202, 0.14);
    color: #73daca;
    border-radius: 999px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 11px;
}
.hl-pill-off {
    background-color: rgba(247, 118, 142, 0.14);
    color: #f7768e;
    border-radius: 999px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 11px;
}
.hl-pill-accent {
    background-color: rgba(122, 162, 247, 0.16);
    color: #7aa2f7;
    border-radius: 999px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
.hl-card {
    background-color: #191d24;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 14px;
    padding: 14px;
}
.hl-action-btn {
    border-radius: 11px;
    padding: 10px 8px;
    background-color: #222731;
    border: 1px solid rgba(255, 255, 255, 0.06);
}
.hl-action-btn:hover {
    background-color: #2b3240;
    border-color: rgba(122, 162, 247, 0.45);
}
.hl-code {
    font-family: monospace;
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 3px;
    color: #7aa2f7;
}
.hl-mono {
    font-family: monospace;
    font-size: 11px;
}
.hl-bubble-user {
    background-color: rgba(122, 162, 247, 0.18);
    border: 1px solid rgba(122, 162, 247, 0.34);
    border-radius: 14px;
    padding: 10px 14px;
}
.hl-bubble-ai {
    background-color: #191d24;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
    padding: 10px 14px;
}
.hl-composer {
    background-color: #191d24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 14px;
    padding: 8px 10px;
}
.hl-muted {
    color: #858e9e;
    font-size: 12px;
}
"""


def _fmt_relative(ts: int | float) -> str:
    if not ts:
        return "Paired"
    diff = max(0, int(time.time() - ts))
    if diff < 60:
        return "Just now"
    if diff < 3600:
        return f"{diff // 60} min ago"
    if diff < 86400:
        return f"{diff // 3600} h ago"
    return f"{diff // 86400} d ago"


def run_gui(open_send_file: bool = False) -> int:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango
    except Exception as exc:
        print(
            f"HyprLink GUI requires GTK4, Libadwaita, and PyGObject ({exc}).\n"
            "Install on Arch Linux: sudo pacman -S python-gobject gtk4 libadwaita",
            file=sys.stderr,
        )
        return 1

    def esc(text: Any) -> str:
        return GLib.markup_escape_text(str(text or ""))

    class HyprLinkWindow(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application, *, auto_send_file: bool = False):
            super().__init__(application=app, title="HyprLink")
            self.set_default_size(740, 660)
            self.set_size_request(560, 500)

            self._refresh_busy = False
            self._syncing_switches = False
            self._last_fp = ""
            self._last_base_url = ""
            self._clip_filter = ""
            self._all_clips: list[dict] = []
            self._pair_rows: list[Gtk.Widget] = []
            self._device_rows: list[Gtk.Widget] = []
            self._notif_rows: list[Gtk.Widget] = []
            self._clip_rows: list[Gtk.Widget] = []

            # AI Assistant state
            self._ai_loaded = False
            self._ai_busy = False
            self._ai_session_id = ""
            self._ai_sessions: list[dict] = []
            self._ai_config: dict = {}
            self._ai_history_sig = ""

            self.toast_overlay = Adw.ToastOverlay()
            self.set_content(self.toast_overlay)

            toolbar_view = Adw.ToolbarView()
            self.toast_overlay.set_child(toolbar_view)

            # ---- HeaderBar --------------------------------------------------
            header = Adw.HeaderBar()
            toolbar_view.add_top_bar(header)

            self.status_pill = Gtk.Label(label="Checking…")
            self.status_pill.add_css_class("hl-pill-off")
            header.pack_start(self.status_pill)

            self.daemon_switch = Gtk.Switch()
            self.daemon_switch.set_valign(Gtk.Align.CENTER)
            self.daemon_switch.set_tooltip_text("Enable or stop the HyprLink HTTPS daemon")
            self.daemon_switch.connect("state-set", self._on_daemon_switch)
            header.pack_end(self.daemon_switch)

            refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
            refresh_btn.set_tooltip_text("Refresh status")
            refresh_btn.connect("clicked", lambda _b: self._refresh_async())
            header.pack_end(refresh_btn)

            self.stack = Adw.ViewStack()
            switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
            header.set_title_widget(switcher)
            toolbar_view.set_content(self.stack)

            # ---- Pages ------------------------------------------------------
            self._build_overview_page()
            self._build_clipboard_page()
            self._build_assistant_page()
            self._build_settings_page()

            self.stack.connect("notify::visible-child-name", self._on_tab_changed)

            self._refresh_async()
            GLib.timeout_add_seconds(3, self._tick)
            if auto_send_file:
                GLib.idle_add(lambda: (self._on_send_file(None), False)[1])

        # =====================================================================
        # Page 1: Overview (Phone, Quick Actions, Notifications, Pairing, TLS)
        # =====================================================================
        def _build_overview_page(self) -> None:
            page = Adw.PreferencesPage()

            # -- Hero Connected Phone + Action Grid
            hero_group = Adw.PreferencesGroup()
            hero_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            hero_card.add_css_class("hl-card")

            top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            phone_icon = Gtk.Image.new_from_icon_name("phone-symbolic")
            phone_icon.set_pixel_size(28)
            top_row.append(phone_icon)

            title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            title_col.set_hexpand(True)
            self.phone_title_lbl = Gtk.Label(label="No phone connected", xalign=0)
            self.phone_title_lbl.add_css_class("title-4")
            self.phone_sub_lbl = Gtk.Label(label="Open HyprLink on Android on the same Wi-Fi", xalign=0)
            self.phone_sub_lbl.add_css_class("hl-muted")
            self.phone_sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            title_col.append(self.phone_title_lbl)
            title_col.append(self.phone_sub_lbl)
            top_row.append(title_col)

            self.battery_pill = Gtk.Label(label="")
            self.battery_pill.add_css_class("hl-pill-accent")
            self.battery_pill.set_valign(Gtk.Align.CENTER)
            self.battery_pill.set_visible(False)
            top_row.append(self.battery_pill)
            hero_card.append(top_row)

            # 4 Quick Actions
            actions = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
            specs = [
                ("Send File", "document-send-symbolic", self._on_send_file),
                ("Push Clipboard", "edit-paste-symbolic", self._on_push_clipboard),
                ("Phone Screen", "video-display-symbolic", self._on_scrcpy),
                ("Ring Phone", "audio-volume-high-symbolic", self._on_ring),
            ]
            for idx, (label, icon_name, handler) in enumerate(specs):
                btn = Gtk.Button()
                btn.add_css_class("hl-action-btn")
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
                box.set_halign(Gtk.Align.CENTER)
                box.append(Gtk.Image.new_from_icon_name(icon_name))
                lbl = Gtk.Label(label=label)
                lbl.add_css_class("caption-heading")
                box.append(lbl)
                btn.set_child(box)
                btn.connect("clicked", handler)
                actions.attach(btn, idx, 0, 1, 1)
            hero_card.append(actions)
            hero_group.add(hero_card)
            page.add(hero_group)

            # -- Pending Pairing Requests (only shown when active)
            self.pair_group = Adw.PreferencesGroup(
                title="Pending Pairing Requests",
                description="Verify that the 6-digit code matches your phone before approving.",
            )
            self.pair_group.set_visible(False)
            page.add(self.pair_group)

            # -- Recent Phone Notifications (shown when notifications exist)
            self.notif_group = Adw.PreferencesGroup(
                title="Recent Phone Notifications",
                description="Click to open on PC via scrcpy.",
            )
            self.notif_group.set_visible(False)
            page.add(self.notif_group)

            # -- Paired Devices
            self.devices_group = Adw.PreferencesGroup(
                title="Paired Devices",
                description="Hardware-backed EC P-256 vault keys trusted on this desktop.",
            )
            page.add(self.devices_group)

            # -- Connection & TLS Pinning
            conn_group = Adw.PreferencesGroup(title="Connection &amp; TLS Pinning")
            self.url_row = Adw.ActionRow(title="Bridge Endpoint", subtitle="—")
            open_web_btn = Gtk.Button.new_from_icon_name("web-browser-symbolic")
            open_web_btn.set_valign(Gtk.Align.CENTER)
            open_web_btn.set_tooltip_text("Open local web status page")
            open_web_btn.add_css_class("flat")
            open_web_btn.connect("clicked", self._on_open_web)
            self.url_row.add_suffix(open_web_btn)
            conn_group.add(self.url_row)

            self.fp_row = Adw.ActionRow(title="TLS SHA-256 Fingerprint", subtitle="—")
            copy_fp_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
            copy_fp_btn.set_valign(Gtk.Align.CENTER)
            copy_fp_btn.set_tooltip_text("Copy TLS fingerprint")
            copy_fp_btn.add_css_class("flat")
            copy_fp_btn.connect("clicked", self._on_copy_fp)
            self.fp_row.add_suffix(copy_fp_btn)
            conn_group.add(self.fp_row)
            page.add(conn_group)

            item = self.stack.add_titled(page, "overview", "Overview")
            item.set_icon_name("phone-symbolic")

        # =====================================================================
        # Page 2: Clipboard
        # =====================================================================
        def _build_clipboard_page(self) -> None:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)
            outer.set_margin_start(16)
            outer.set_margin_end(16)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.clip_search = Gtk.SearchEntry()
            self.clip_search.set_placeholder_text("Filter clipboard history…")
            self.clip_search.set_hexpand(True)
            self.clip_search.connect("search-changed", self._on_clip_search)
            bar.append(self.clip_search)

            push_btn = Gtk.Button(label="Push to Phone")
            push_btn.add_css_class("suggested-action")
            push_btn.connect("clicked", self._on_push_clipboard)
            bar.append(push_btn)

            clear_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            clear_btn.set_tooltip_text("Clear clipboard history")
            clear_btn.connect("clicked", self._on_clear_clipboard)
            bar.append(clear_btn)
            outer.append(bar)

            scroll = Gtk.ScrolledWindow(vexpand=True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.clip_list_box = Gtk.ListBox()
            self.clip_list_box.set_selection_mode(Gtk.SelectionMode.NONE)
            self.clip_list_box.add_css_class("boxed-list")
            scroll.set_child(self.clip_list_box)
            outer.append(scroll)

            item = self.stack.add_titled(outer, "clipboard", "Clipboard")
            item.set_icon_name("edit-paste-symbolic")

        # =====================================================================
        # Page 3: AI Assistant (Native Desktop Chat)
        # =====================================================================
        def _build_assistant_page(self) -> None:
            self.ai_stack = Gtk.Stack()

            # State A: No AI backend configured
            unavail = Adw.StatusPage(
                icon_name="system-search-symbolic",
                title="AI Assistant Disabled",
                description=(
                    "HyprLink runs standalone without an AI backend by default.\n"
                    "Configure ai_agent in ~/.config/hyprlink/config.json — or connect "
                    "huhncares-cmd/dotfiles — to chat with your desktop assistant here and on your phone."
                ),
            )
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_box.set_halign(Gtk.Align.CENTER)
            self.ai_enable_btn = Gtk.Button(label="Enable AI Assistant")
            self.ai_enable_btn.add_css_class("suggested-action")
            self.ai_enable_btn.add_css_class("pill")
            self.ai_enable_btn.connect("clicked", self._on_enable_ai_from_tab)
            btn_box.append(self.ai_enable_btn)
            unavail.set_child(btn_box)
            self.ai_stack.add_named(unavail, "disabled")

            # State B: Live Chat UI
            chat_root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            chat_root.set_margin_top(10)
            chat_root.set_margin_bottom(12)
            chat_root.set_margin_start(14)
            chat_root.set_margin_end(14)

            # Top chat controls
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.session_dropdown = Gtk.DropDown.new_from_strings(["New Chat"])
            self.session_dropdown.set_hexpand(True)
            self.session_dropdown.connect("notify::selected", self._on_session_selected)
            top.append(self.session_dropdown)

            self.ai_model_pill = Gtk.Label(label="AI")
            self.ai_model_pill.add_css_class("hl-pill-accent")
            self.ai_model_pill.set_valign(Gtk.Align.CENTER)
            top.append(self.ai_model_pill)

            new_chat_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
            new_chat_btn.set_tooltip_text("New chat")
            new_chat_btn.connect("clicked", self._on_ai_new_chat)
            top.append(new_chat_btn)
            chat_root.append(top)

            # Messages scroll area
            self.ai_scroll = Gtk.ScrolledWindow(vexpand=True)
            self.ai_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.ai_messages_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            self.ai_messages_box.set_margin_top(4)
            self.ai_messages_box.set_margin_bottom(8)
            self.ai_scroll.set_child(self.ai_messages_box)
            chat_root.append(self.ai_scroll)

            # Live busy status line
            self.ai_status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.ai_spinner = Gtk.Spinner()
            self.ai_status_lbl = Gtk.Label(label="", xalign=0)
            self.ai_status_lbl.add_css_class("hl-muted")
            self.ai_status_row.append(self.ai_spinner)
            self.ai_status_row.append(self.ai_status_lbl)
            self.ai_status_row.set_visible(False)
            chat_root.append(self.ai_status_row)

            # Composer card
            comp = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            comp.add_css_class("hl-composer")

            input_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.ai_entry = Gtk.Entry()
            self.ai_entry.set_placeholder_text("Ask your desktop assistant…")
            self.ai_entry.set_hexpand(True)
            self.ai_entry.connect("activate", self._on_ai_send)
            input_row.append(self.ai_entry)

            self.ai_send_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
            self.ai_send_btn.add_css_class("suggested-action")
            self.ai_send_btn.add_css_class("circular")
            self.ai_send_btn.set_tooltip_text("Send message")
            self.ai_send_btn.connect("clicked", self._on_ai_send)
            input_row.append(self.ai_send_btn)
            comp.append(input_row)

            chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.chip_ctx = Gtk.ToggleButton(label="Context")
            self.chip_ctx.add_css_class("flat")
            self.chip_ctx.connect("toggled", lambda b: self._on_ai_opt("screen_context", b.get_active()))
            self.chip_shot = Gtk.ToggleButton(label="Screenshot")
            self.chip_shot.add_css_class("flat")
            self.chip_shot.connect("toggled", lambda b: self._on_ai_opt("attach_screenshot", b.get_active()))
            self.chip_shell = Gtk.ToggleButton(label="Shell")
            self.chip_shell.add_css_class("flat")
            self.chip_shell.connect("toggled", lambda b: self._on_ai_opt("system_actions", b.get_active()))
            for c in (self.chip_ctx, self.chip_shot, self.chip_shell):
                chips.append(c)
            comp.append(chips)
            chat_root.append(comp)

            self.ai_stack.add_named(chat_root, "chat")

            item = self.stack.add_titled(self.ai_stack, "assistant", "Assistant")
            item.set_icon_name("starred-symbolic")

        # =====================================================================
        # Page 4: Settings
        # =====================================================================
        def _build_settings_page(self) -> None:
            page = Adw.PreferencesPage()

            # Desktop Integration
            integ = Adw.PreferencesGroup(title="Desktop Integration")

            self.tray_row = Adw.SwitchRow(
                title="System Tray Icon",
                subtitle="Show quick-action tray icon in Waybar / DE status bars (restart bridge to apply)",
            )
            self.tray_row.connect("notify::active", self._on_tray_toggled)
            integ.add(self.tray_row)

            self.mode_row = Adw.ComboRow(
                title="Hyprland Dispatcher Mode",
                subtitle="Auto-detects Hyprland 0.55+ Lua configs vs classic hyprland.conf",
            )
            self.mode_row.set_model(Gtk.StringList.new(["Auto", "Lua (hl.dsp)", "Classic (hyprland.conf)"]))
            self.mode_row.connect("notify::selected", self._on_mode_changed)
            integ.add(self.mode_row)

            self.ai_row = Adw.SwitchRow(
                title="AI Assistant on Phone &amp; Desktop",
                subtitle="Disabled by default in standalone mode",
            )
            self.ai_row.connect("notify::active", self._on_ai_toggled)
            integ.add(self.ai_row)

            restart_row = Adw.ActionRow(
                title="Restart Background Bridge",
                subtitle="Applies tray icon or config changes without unpairing devices",
            )
            restart_btn = Gtk.Button(label="Restart")
            restart_btn.set_valign(Gtk.Align.CENTER)
            restart_btn.connect("clicked", self._on_restart_daemon)
            restart_row.add_suffix(restart_btn)
            integ.add(restart_row)
            page.add(integ)

            # Security
            sec_group = Adw.PreferencesGroup(
                title="Security",
                description="Invalidate active tokens or remove all trusted phones.",
            )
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
            page.add(sec_group)

            # About
            about_group = Adw.PreferencesGroup(title="About")
            about_row = Adw.ActionRow(
                title="HyprLink Desktop",
                subtitle=f"Version {VERSION} · Local HTTPS/TLS Bridge · GNU GPLv3",
            )
            about_group.add(about_row)
            page.add(about_group)

            item = self.stack.add_titled(page, "settings", "Settings")
            item.set_icon_name("emblem-system-symbolic")

        # =====================================================================
        # Live Refresh Loop
        # =====================================================================
        def _tick(self) -> bool:
            self._refresh_async()
            if self.stack.get_visible_child_name() == "assistant" and self._ai_busy:
                self._refresh_ai_live()
            return True

        def _toast(self, message: str) -> None:
            if not message:
                return
            self.toast_overlay.add_toast(Adw.Toast.new(message))

        def _on_tab_changed(self, stack, _pspec) -> None:
            if stack.get_visible_child_name() == "assistant" and not self._ai_loaded:
                self._load_ai_state_async()

        def _refresh_async(self) -> None:
            if self._refresh_busy:
                return
            self._refresh_busy = True

            def worker() -> None:
                try:
                    # Fast pass first (local JSON + socket check: <30ms) so UI never flashes "Checking…"
                    fast_phone = desk._phone_state()
                    fast_connected = (time.time() - float(fast_phone.get("last_seen") or 0)) < 180
                    fast_data = {
                        "info": srv.bridge_info(),
                        "phone": {
                            "connected": fast_connected,
                            "bridge_connected": fast_connected,
                            "adb_connected": False,
                            "name": fast_phone.get("name") or fast_phone.get("model") or ("Android Phone" if fast_connected else ""),
                            "ip": fast_phone.get("ip") or "",
                            "battery": int(fast_phone.get("battery", -1)),
                            "charging": bool(fast_phone.get("charging", False)),
                        },
                        "pair_requests": sec.pending_pair_requests(),
                        "devices": sec.list_devices(),
                        "notifs": desk.phone_notifications()[:5],
                        "clipboard": desk.clipboard_history()[:40],
                        "mode": config.hyprland_mode(),
                        "tray": config.tray_icon_enabled(),
                    }
                    GLib.idle_add(self._apply_snapshot, fast_data, True)
                    # Full pass including live ADB check
                    full_data = dict(fast_data)
                    full_data["phone"] = desk.phone_status()
                except Exception as exc:
                    full_data = {"error": str(exc)}
                GLib.idle_add(self._apply_snapshot, full_data, False)

            threading.Thread(target=worker, daemon=True).start()

        def _apply_snapshot(self, data: dict, intermediate: bool = False) -> bool:
            if not intermediate:
                self._refresh_busy = False
            if "error" in data:
                return False

            info = data.get("info") or {}
            phone = data.get("phone") or {}
            running = bool(info.get("running"))
            caps = info.get("capabilities") or {}

            self._syncing_switches = True
            try:
                self.daemon_switch.set_active(running)
                self.status_pill.set_label("Running" if running else "Stopped")
                self.status_pill.remove_css_class("hl-pill-ok" if not running else "hl-pill-off")
                self.status_pill.add_css_class("hl-pill-ok" if running else "hl-pill-off")

                self.tray_row.set_active(bool(data.get("tray", True)))
                ai_avail = bool(caps.get("ai_available"))
                ai_on = bool(caps.get("ai"))
                self.ai_row.set_sensitive(ai_avail)
                self.ai_row.set_active(ai_on)
                self.ai_row.set_subtitle(
                    "Visible in HyprLink app &amp; Assistant tab"
                    if ai_on
                    else ("Hidden — toggle to enable" if ai_avail else "No AI backend configured in ~/.config/hyprlink/config.json")
                )

                # Switch Assistant stack state
                if ai_avail and ai_on:
                    self.ai_stack.set_visible_child_name("chat")
                    if not self._ai_loaded and self.stack.get_visible_child_name() == "assistant":
                        self._load_ai_state_async()
                else:
                    self.ai_stack.set_visible_child_name("disabled")
                    self.ai_enable_btn.set_visible(ai_avail)

                mode = str(data.get("mode") or "auto")
                idx = {"auto": 0, "lua": 1, "classic": 2}.get(mode, 0)
                if self.mode_row.get_selected() != idx:
                    self.mode_row.set_selected(idx)
            finally:
                self._syncing_switches = False

            # Phone hero card
            if phone.get("connected"):
                name = str(phone.get("name") or "Android Phone")
                parts = []
                if phone.get("bridge_connected"):
                    parts.append("HyprLink")
                if phone.get("adb_connected"):
                    parts.append("Wireless ADB")
                if phone.get("ip"):
                    parts.append(str(phone["ip"]))
                self.phone_title_lbl.set_label(name)
                self.phone_sub_lbl.set_label(" · ".join(parts) if parts else "Connected")
                bat = int(phone.get("battery", -1))
                if bat >= 0:
                    ch = " ⚡" if phone.get("charging") else ""
                    self.battery_pill.set_label(f"{bat}%{ch}")
                    self.battery_pill.set_visible(True)
                else:
                    self.battery_pill.set_visible(False)
            else:
                self.phone_title_lbl.set_label("No phone connected")
                self.phone_sub_lbl.set_label("Open HyprLink on Android on the same Wi-Fi network")
                self.battery_pill.set_visible(False)

            # Endpoints & TLS
            ips = info.get("lan_ips") or []
            port = info.get("port", 8765)
            self._last_base_url = str(info.get("base_url") or f"https://127.0.0.1:{port}")
            url_text = ", ".join(f"https://{ip}:{port}" for ip in ips[:2]) if ips else self._last_base_url
            self.url_row.set_subtitle(esc(url_text))

            fp = str(info.get("cert_sha256") or "")
            self._last_fp = fp
            self.fp_row.set_subtitle(esc(fp[:47] + "…" if len(fp) > 47 else fp))

            # Pending pairing requests
            for old in self._pair_rows:
                self.pair_group.remove(old)
            self._pair_rows.clear()
            reqs = data.get("pair_requests") or []
            self.pair_group.set_visible(len(reqs) > 0)
            for req in reqs:
                rid = str(req.get("id") or "")
                row = Adw.ActionRow(
                    title=esc(req.get("name") or "Smartphone"),
                    subtitle=esc(f"{req.get('ip', '')} · expires in {req.get('expires_in', 0)}s"),
                )
                code_lbl = Gtk.Label(label=str(req.get("code") or ""))
                code_lbl.add_css_class("hl-code")
                code_lbl.set_margin_end(10)
                approve_btn = Gtk.Button(label="Approve")
                approve_btn.set_valign(Gtk.Align.CENTER)
                approve_btn.add_css_class("suggested-action")
                approve_btn.connect("clicked", lambda _b, r=rid: self._decide_pair(r, True))
                deny_btn = Gtk.Button(label="Deny")
                deny_btn.set_valign(Gtk.Align.CENTER)
                deny_btn.connect("clicked", lambda _b, r=rid: self._decide_pair(r, False))
                row.add_suffix(code_lbl)
                row.add_suffix(approve_btn)
                row.add_suffix(deny_btn)
                self.pair_group.add(row)
                self._pair_rows.append(row)

            # Recent phone notifications
            for old in self._notif_rows:
                self.notif_group.remove(old)
            self._notif_rows.clear()
            notifs = data.get("notifs") or []
            self.notif_group.set_visible(len(notifs) > 0)
            for n in notifs:
                app_n = str(n.get("app_name") or "Phone")
                title = str(n.get("title") or app_n)
                text = str(n.get("text") or "").replace("\n", " ").strip()
                pkg = str(n.get("package") or "")
                nkey = str(n.get("key") or "")
                row = Adw.ActionRow(
                    title=esc(f"{app_n} · {title}" if title.lower() != app_n.lower() else title),
                    subtitle=esc(f"{n.get('time', '')} — {text[:90]}"),
                )
                row.set_activatable(True)
                row.connect("activated", lambda _r, p=pkg, a=app_n, k=nkey: self._open_notif_on_pc(k, p, a))
                open_ic = Gtk.Image.new_from_icon_name("go-next-symbolic")
                open_ic.set_valign(Gtk.Align.CENTER)
                row.add_suffix(open_ic)
                self.notif_group.add(row)
                self._notif_rows.append(row)

            # Paired devices
            for old in self._device_rows:
                self.devices_group.remove(old)
            self._device_rows.clear()
            devices = data.get("devices") or []
            if not devices:
                empty = Adw.ActionRow(
                    title="No paired devices yet",
                    subtitle="Tap Unlock in the Android app to initiate a 6-digit pairing request.",
                )
                self.devices_group.add(empty)
                self._device_rows.append(empty)
            else:
                for dev in devices:
                    did = str(dev.get("device_id") or dev.get("id") or "")
                    row = Adw.ActionRow(
                        title=esc(dev.get("name") or "Smartphone"),
                        subtitle=esc(f"Paired · {_fmt_relative(dev.get('last_used') or dev.get('created') or 0)}"),
                    )
                    row.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
                    del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
                    del_btn.set_valign(Gtk.Align.CENTER)
                    del_btn.set_tooltip_text("Revoke device")
                    del_btn.add_css_class("flat")
                    del_btn.connect("clicked", lambda _b, d=did: self._revoke_device(d))
                    row.add_suffix(del_btn)
                    self.devices_group.add(row)
                    self._device_rows.append(row)

            # Clipboard list
            self._all_clips = data.get("clipboard") or []
            self._render_clipboard()
            return False

        def _render_clipboard(self) -> None:
            while True:
                child = self.clip_list_box.get_first_child()
                if child is None:
                    break
                self.clip_list_box.remove(child)
            q = self._clip_filter.lower().strip()
            clips = [
                c for c in self._all_clips
                if not q or q in str(c.get("text") or c.get("filename") or "").lower()
            ]
            if not clips:
                row = Adw.ActionRow(title="No clipboard entries" if not q else "No matching clipboard entries")
                self.clip_list_box.append(row)
                return
            for entry in clips:
                eid = str(entry.get("id") or "")
                kind = str(entry.get("kind") or "text")
                raw_text = str(entry.get("filename") or entry.get("text") or "").replace("\n", " ").strip()
                title = raw_text[:72] + ("…" if len(raw_text) > 72 else "")
                pinned = bool(entry.get("pinned"))
                row = Adw.ActionRow(
                    title=esc(title or "(empty)"),
                    subtitle=esc(f"{'Pinned · ' if pinned else ''}{kind.capitalize()} · {entry.get('time', '')}"),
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
                self.clip_list_box.append(row)

        # =====================================================================
        # AI Assistant Backend Integration
        # =====================================================================
        def _load_ai_state_async(self, agent_args: list[str] | None = None) -> None:
            def work() -> None:
                st = srv.run_agent(agent_args or ["--status"], timeout=20)
                GLib.idle_add(self._apply_ai_state, st)

            threading.Thread(target=work, daemon=True).start()

        def _refresh_ai_live(self) -> None:
            try:
                live = qc.read_json(qc.runtime_path("ai-live.json"), None)
                if isinstance(live, dict) and live.get("history"):
                    GLib.idle_add(self._apply_ai_state, live)
            except Exception:
                pass

        def _apply_ai_state(self, st: dict) -> bool:
            if not isinstance(st, dict) or st.get("ai_disabled"):
                return False
            self._ai_loaded = True
            cfg = st.get("config")
            if isinstance(cfg, dict):
                self._ai_config = cfg
                model = str(cfg.get("model") or cfg.get("provider") or "AI")
                self.ai_model_pill.set_label(model[:22])
                self._syncing_switches = True
                try:
                    self.chip_ctx.set_active(cfg.get("screen_context", True) is not False)
                    self.chip_shot.set_active(
                        cfg.get("screen_context", True) is not False and cfg.get("attach_screenshot", True) is not False
                    )
                    self.chip_shell.set_active(cfg.get("system_actions", True) is not False)
                finally:
                    self._syncing_switches = False

            sess = st.get("session")
            if isinstance(sess, dict) and sess.get("id"):
                self._ai_session_id = str(sess["id"])

            sessions = st.get("sessions")
            if isinstance(sessions, list) and sessions:
                self._ai_sessions = sessions
                titles = [str(s.get("title") or "New Chat")[:40] for s in sessions]
                self._syncing_switches = True
                try:
                    self.session_dropdown.set_model(Gtk.StringList.new(titles))
                    sel = next((i for i, s in enumerate(sessions) if str(s.get("id")) == self._ai_session_id), 0)
                    self.session_dropdown.set_selected(sel)
                finally:
                    self._syncing_switches = False

            live_status = str(st.get("live_status") or "").strip()
            if self._ai_busy and live_status:
                self.ai_status_lbl.set_label(live_status)
                self.ai_status_row.set_visible(True)
                self.ai_spinner.start()

            history = st.get("history")
            if isinstance(history, list):
                sig = str([(m.get("role"), len(str(m.get("text") or "")), m.get("streaming")) for m in history])
                if sig != self._ai_history_sig:
                    self._ai_history_sig = sig
                    self._render_ai_messages(history)
            return False

        def _render_ai_messages(self, history: list[dict]) -> None:
            while True:
                child = self.ai_messages_box.get_first_child()
                if child is None:
                    break
                self.ai_messages_box.remove(child)

            if not history:
                empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                empty.set_valign(Gtk.Align.CENTER)
                empty.set_vexpand(True)
                empty.set_margin_top(48)
                t = Gtk.Label(label="How can I help?")
                t.add_css_class("title-3")
                sub = Gtk.Label(label="Shared sessions with your Quickshell sidebar & HyprLink Android app.")
                sub.add_css_class("hl-muted")
                empty.append(t)
                empty.append(sub)
                self.ai_messages_box.append(empty)
                return

            for msg in history[-30:]:
                role = str(msg.get("role") or "assistant")
                text = str(msg.get("text") or "").strip()
                if not text:
                    continue
                is_user = role == "user"
                bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                bubble.add_css_class("hl-bubble-user" if is_user else "hl-bubble-ai")
                bubble.set_halign(Gtk.Align.END if is_user else Gtk.Align.START)

                lbl = Gtk.Label(label=text, xalign=0)
                lbl.set_wrap(True)
                lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                lbl.set_max_width_chars(62)
                lbl.set_selectable(True)
                bubble.append(lbl)

                if not is_user:
                    foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    ts = Gtk.Label(label=str(msg.get("timestamp") or ""))
                    ts.add_css_class("hl-muted")
                    foot.append(ts)
                    cp_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
                    cp_btn.add_css_class("flat")
                    cp_btn.set_tooltip_text("Copy response")
                    cp_btn.connect("clicked", lambda _b, t=text: self._copy_text(t, "Response copied"))
                    foot.append(cp_btn)
                    bubble.append(foot)
                self.ai_messages_box.append(bubble)

            GLib.idle_add(self._scroll_ai_bottom)

        def _scroll_ai_bottom(self) -> bool:
            adj = self.ai_scroll.get_vadjustment()
            adj.set_value(adj.get_upper())
            return False

        def _on_ai_send(self, _widget) -> None:
            text = self.ai_entry.get_text().strip()
            if not text or self._ai_busy:
                return
            self.ai_entry.set_text("")
            self._ai_busy = True
            self.ai_send_btn.set_sensitive(False)
            self.ai_status_lbl.set_label("Thinking…")
            self.ai_status_row.set_visible(True)
            self.ai_spinner.start()

            def work() -> None:
                args = ["--send", text]
                if self._ai_session_id:
                    args += ["--session", self._ai_session_id]
                res = srv.run_agent(args, timeout=180)
                GLib.idle_add(self._on_ai_send_done, res)

            threading.Thread(target=work, daemon=True).start()

        def _on_ai_send_done(self, res: dict) -> bool:
            self._ai_busy = False
            self.ai_send_btn.set_sensitive(True)
            self.ai_spinner.stop()
            self.ai_status_row.set_visible(False)
            if isinstance(res, dict) and res.get("error"):
                self._toast(str(res["error"]))
            else:
                self._apply_ai_state(res)
            return False

        def _on_ai_new_chat(self, _btn) -> None:
            self._ai_history_sig = ""
            self._load_ai_state_async(["--session-new"])

        def _on_session_selected(self, dropdown, _pspec) -> None:
            if self._syncing_switches:
                return
            idx = dropdown.get_selected()
            if 0 <= idx < len(self._ai_sessions):
                sid = str(self._ai_sessions[idx].get("id") or "")
                if sid and sid != self._ai_session_id:
                    self._ai_history_sig = ""
                    self._load_ai_state_async(["--session-switch", sid])

        def _on_ai_opt(self, key: str, value: bool) -> None:
            if self._syncing_switches:
                return
            import json

            patch: dict[str, Any] = {key: value}
            if key == "attach_screenshot" and value:
                patch["screen_context"] = True
            self._load_ai_state_async(["--save-config", json.dumps(patch)])

        def _on_enable_ai_from_tab(self, _btn) -> None:
            self._run_bg(
                lambda: (config.set_ai_enabled(True), {"action_message": "AI Assistant enabled"})[1]
            )

        # =====================================================================
        # Actions
        # =====================================================================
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

        def _copy_text(self, text: str, label: str) -> None:
            def work() -> None:
                desk.write_clipboard(text)
                GLib.idle_add(self._toast, label)

            threading.Thread(target=work, daemon=True).start()

        def _on_daemon_switch(self, _sw, state: bool) -> bool:
            if self._syncing_switches:
                return False
            if state:
                self._run_bg(lambda: (srv.start_daemon(force=True), {"action_message": "HyprLink daemon started"})[1])
            else:
                self._run_bg(lambda: (srv.stop_daemon(disable=True), {"action_message": "HyprLink daemon stopped"})[1])
            return False

        def _on_restart_daemon(self, _btn) -> None:
            self._run_bg(lambda: (srv.stop_daemon(), srv.start_daemon(force=True), {"action_message": "Bridge restarted"})[2])

        def _on_push_clipboard(self, _btn) -> None:
            self._run_bg(desk.push_clipboard_to_phone)

        def _on_scrcpy(self, _btn) -> None:
            self._run_bg(desk.launch_scrcpy)

        def _on_ring(self, _btn) -> None:
            self._run_bg(desk.ping_phone)

        def _on_send_file(self, _btn) -> None:
            dialog = Gtk.FileDialog(title="Send File to Phone")

            def on_done(dlg, res) -> None:
                try:
                    gfile = dlg.open_finish(res)
                except Exception:
                    return
                if gfile and gfile.get_path():
                    path = gfile.get_path()
                    self._run_bg(lambda: desk.share_file_to_phone(path))

            dialog.open(self, None, on_done)

        def _on_open_web(self, _btn) -> None:
            if self._last_base_url:
                try:
                    import subprocess

                    subprocess.Popen(["xdg-open", self._last_base_url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    pass

        def _on_copy_fp(self, _btn) -> None:
            if self._last_fp:
                self._copy_text(self._last_fp, "TLS fingerprint copied to clipboard")

        def _open_notif_on_pc(self, key: str, pkg: str, app_name: str) -> None:
            def work() -> dict:
                opened = desk.queue_phone_open(key, pkg)
                return desk.launch_scrcpy(pkg, app_name, open_via_phone=opened)

            self._run_bg(work)

        def _decide_pair(self, request_id: str, approve: bool) -> None:
            self._run_bg(
                lambda: sec.decide_pair_request(request_id, approve),
                toast_text="Device paired" if approve else "Pairing denied",
            )

        def _revoke_device(self, device_id: str) -> None:
            self._run_bg(lambda: (sec.revoke_devices(device_id), {"action_message": "Device removed"})[1])

        def _on_clip_search(self, entry) -> None:
            self._clip_filter = entry.get_text()
            self._render_clipboard()

        def _push_clip_entry(self, text: str) -> None:
            def work() -> dict:
                desk.write_clipboard(text)
                return desk.push_clipboard_to_phone()

            self._run_bg(work, toast_text="Copied & sent to phone")

        def _clip_action(self, action: str, entry_id: str) -> None:
            self._run_bg(lambda: (desk.clipboard_action(action, entry_id), {"action_message": ""})[1])

        def _on_clear_clipboard(self, _btn) -> None:
            self._run_bg(lambda: (desk.clipboard_action("clear"), {"action_message": "Clipboard cleared"})[1])

        def _on_tray_toggled(self, row, _pspec) -> None:
            if self._syncing_switches:
                return
            active = row.get_active()
            config.save_user_config({"tray_icon": active})
            self._toast("System tray icon enabled — click Restart to apply" if active else "System tray icon disabled — click Restart to apply")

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
                lambda: (config.set_ai_enabled(active), {"action_message": "AI Assistant enabled" if active else "AI Assistant hidden"})[1]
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
                win = HyprLinkWindow(self, auto_send_file=open_send_file)
            elif open_send_file:
                GLib.idle_add(lambda: (win._on_send_file(None), False)[1])
            win.present()

    app = HyprLinkApp()
    return app.run(None)
