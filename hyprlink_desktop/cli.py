"""CLI entry point for `hyprlink` (supports clean subcommands and 100% legacy flags)."""

from __future__ import annotations

import argparse
import json
import sys

from . import config
from . import desktop as desk
from . import security as sec
from . import server as srv
from .version import VERSION


def _out(data) -> None:
    print(json.dumps(data, ensure_ascii=False))


def _translate_subcommand(argv: list[str]) -> list[str]:
    """Translates modern subcommands into canonical flags so one parser handles both cleanly."""
    if not argv or argv[0].startswith("-"):
        return argv
    cmd = argv[0]
    rest = argv[1:]
    if cmd == "serve":
        return ["--serve", *rest]
    if cmd == "gui":
        return ["--gui", *rest]
    if cmd == "tray":
        return ["--tray", *rest]
    if cmd == "start":
        return ["--daemon", *rest]
    if cmd == "stop":
        return ["--stop", *rest]
    if cmd == "restart":
        return ["--restart", *rest]
    if cmd == "toggle":
        return ["--toggle", *rest]
    if cmd in ("info", "status"):
        return ["--info", *rest]
    if cmd == "logout-all":
        return ["--logout-all", *rest]
    if cmd == "ai":
        sub = rest[0] if rest else "status"
        if sub in ("on", "enable"):
            return ["--ai-enable"]
        if sub in ("off", "disable"):
            return ["--ai-disable"]
        if sub == "toggle":
            return ["--ai-toggle"]
        return ["--info"]
    if cmd == "pair":
        sub = rest[0] if rest else "list"
        if sub == "list":
            return ["--pair-requests"]
        if sub == "approve" and len(rest) >= 2:
            return ["--pair-approve", rest[1]]
        if sub == "deny" and len(rest) >= 2:
            return ["--pair-deny", rest[1]]
        return ["--pair-requests"]
    if cmd == "devices":
        sub = rest[0] if rest else "list"
        if sub == "list":
            return ["--vault-devices"]
        if sub == "revoke" and len(rest) >= 2:
            return ["--vault-revoke", rest[1]]
        if sub == "revoke-all":
            return ["--vault-revoke-all"]
        return ["--vault-devices"]
    if cmd == "phone":
        sub = rest[0] if rest else "status"
        if sub == "status":
            return ["--phone-status"]
        if sub == "ping":
            return ["--phone-ping"]
        if sub == "clipboard":
            return ["--phone-send-clipboard"]
        if sub == "share":
            return ["--phone-share-file", *(rest[1:2])]
        if sub == "scrcpy":
            return ["--phone-scrcpy", *(rest[1:2])]
        return ["--phone-status"]
    if cmd == "setup-uinput":
        return ["--setup-uinput"]
    if cmd == "adb":
        sub = rest[0] if rest else "discover"
        if sub == "pair" and len(rest) >= 3:
            return ["--adb-pair", rest[1], rest[2]]
        return ["--adb-pair-services"]
    if cmd == "clipboard":
        sub = rest[0] if rest else "list"
        if sub == "list":
            return ["--clipboard-list"]
        if sub == "clear":
            return ["--clipboard-clear"]
        if sub == "select" and len(rest) >= 2:
            return ["--clipboard-select", rest[1]]
        if sub == "pin" and len(rest) >= 2:
            return ["--clipboard-pin", rest[1]]
        if sub == "delete" and len(rest) >= 2:
            return ["--clipboard-delete", rest[1]]
        return ["--clipboard-list"]
    return argv


def main(argv: list[str] | None = None) -> None:
    raw = list(sys.argv[1:] if argv is None else argv)
    args_list = _translate_subcommand(raw)

    p = argparse.ArgumentParser(
        prog="hyprlink",
        description="HyprLink Desktop daemon & CLI (HTTPS/TLS bridge for Hyprland + Android)",
    )
    p.add_argument("--version", action="version", version=f"hyprlink-desktop {VERSION}")
    p.add_argument("--gui", action="store_true", help="open the Qt6/QML desktop app")
    p.add_argument("--send-file", action="store_true", help="with --gui, open the Send File dialog immediately")
    p.add_argument("--tray", action="store_true", help="run the StatusNotifierItem system-tray icon")
    p.add_argument("--serve", action="store_true", help="run the HTTPS server in the foreground")
    p.add_argument("--port", type=int, default=None, help="override listening port for --serve")
    p.add_argument("--host", default=None, help="override bind address for --serve")
    p.add_argument("--daemon", action="store_true", help="start the server in the background if enabled")
    p.add_argument("--restart", action="store_true")
    p.add_argument("--stop", action="store_true", help="stop and disable the server")
    p.add_argument("--toggle", action="store_true", help="enable/disable the server")
    p.add_argument("--info", action="store_true", help="print connection info (default)")
    p.add_argument("--logout-all", "--rotate-token", dest="logout_all", action="store_true", help="invalidate all sessions")
    p.add_argument("--ai-enable", action="store_true", help="enable desktop AI assistant integration")
    p.add_argument("--ai-disable", action="store_true", help="disable desktop AI assistant integration")
    p.add_argument("--ai-toggle", action="store_true", help="toggle desktop AI assistant integration")
    p.add_argument("--kde-pair", nargs="?", const="", help="send the web app link to a KDE Connect device")
    p.add_argument("--kde-ask", help="ask the assistant and push the answer via KDE Connect")
    p.add_argument("--clipboard-list", action="store_true")
    p.add_argument("--clipboard-select")
    p.add_argument("--clipboard-pin")
    p.add_argument("--clipboard-delete")
    p.add_argument("--clipboard-clear", action="store_true")
    p.add_argument("--phone-status", action="store_true")
    p.add_argument("--phone-send-clipboard", action="store_true")
    p.add_argument("--phone-share-file", nargs="?", const="")
    p.add_argument("--phone-ping", action="store_true")
    p.add_argument("--phone-scrcpy", nargs="?", const="")
    p.add_argument("--setup-uinput", action="store_true", help="grant /dev/uinput uaccess permission via pkexec")
    p.add_argument("--adb-pair-services", action="store_true", help="discover Android Wireless ADB pairing endpoints")
    p.add_argument("--adb-pair", nargs=2, metavar=("HOST_PORT", "CODE"), help="pair Wireless ADB with IP:Port and 6-digit code")
    p.add_argument("--phone-reply", nargs=2, metavar=("KEY", "TEXT"), help="send an inline reply to a phone notification")
    p.add_argument("--vault-devices", action="store_true", help="list paired phones")
    p.add_argument("--vault-revoke", metavar="DEVICE_ID", help="unpair one phone")
    p.add_argument("--pair-requests", action="store_true", help="list pending pairing requests")
    p.add_argument("--pair-approve", metavar="REQUEST_ID")
    p.add_argument("--pair-deny", metavar="REQUEST_ID")
    p.add_argument("--vault-revoke-all", action="store_true")
    a = p.parse_args(args_list)

    if a.gui:
        from .gui import run_gui

        raise SystemExit(run_gui(open_send_file=a.send_file))
    if a.tray:
        from .tray import run_tray

        raise SystemExit(run_tray())
    if a.serve:
        srv.serve(port_override=a.port, host_override=a.host)
    elif a.daemon:
        _out(srv.start_daemon())
    elif a.restart:
        srv.stop_daemon()
        _out(srv.start_daemon(force=True))
    elif a.stop:
        _out(srv.stop_daemon(disable=True))
    elif a.toggle:
        running = srv.is_running(int(sec.load_config().get("port", sec.DEFAULT_PORT)))
        _out(srv.stop_daemon(disable=True) if running else srv.start_daemon(force=True))
    elif a.logout_all:
        sec.rotate_secret()
        _out(srv.bridge_info())
    elif a.ai_enable or a.ai_disable or a.ai_toggle:
        new_val = True if a.ai_enable else False if a.ai_disable else (not config.ai_enabled())
        res = config.set_ai_enabled(new_val)
        _out({**desk.phone_status(), **res, "bridge": srv.bridge_info(), "pair_requests": sec.pending_pair_requests(), "devices": sec.list_devices()})
    elif a.kde_pair is not None:
        info = srv.start_daemon()
        _out({**info, "kde_push": desk.kde_push(a.kde_pair, url=info["base_url"], ping="HyprLink ready")})
    elif a.kde_ask:
        reply = (srv.run_agent(["--send", a.kde_ask], timeout=240).get("history") or [{}])[-1].get("text", "")
        _out({"ok": True, "reply": reply, "kde_push": desk.kde_push(text=reply[:1800], ping="Reply from assistant")})
    elif a.clipboard_list:
        _out({"ok": True, "text": desk.read_clipboard(), "history": desk.clipboard_history()})
    elif a.clipboard_select:
        entry = next((e for e in desk.clipboard_history() if e["id"] == a.clipboard_select), None)
        if entry:
            desk.write_clipboard(entry["text"])
        _out({"ok": True, "history": desk.clipboard_history()})
    elif a.clipboard_pin or a.clipboard_delete or a.clipboard_clear:
        action = "pin" if a.clipboard_pin else "delete" if a.clipboard_delete else "clear"
        _out({"ok": True, "history": desk.clipboard_action(action, a.clipboard_pin or a.clipboard_delete or "")})
    elif a.phone_status:
        _out({**desk.phone_status(), "bridge": srv.bridge_info(), "pair_requests": sec.pending_pair_requests(), "devices": sec.list_devices()})
    elif a.phone_send_clipboard:
        _out({**desk.phone_send_clipboard(), "bridge": srv.bridge_info()})
    elif a.phone_share_file is not None:
        _out({**desk.phone_share_file(a.phone_share_file), "bridge": srv.bridge_info()})
    elif a.phone_ping:
        _out({**desk.phone_ping(), "bridge": srv.bridge_info(), "pair_requests": sec.pending_pair_requests(), "devices": sec.list_devices()})
    elif a.phone_scrcpy is not None:
        res = desk.launch_scrcpy(a.phone_scrcpy)
        _out({
            **desk.phone_status(res.get("action_message") or res.get("error") or ""),
            "scrcpy_ok": bool(res.get("ok")),
            "adb_missing": bool(res.get("adb_missing")),
            "bridge": srv.bridge_info(),
            "pair_requests": sec.pending_pair_requests(),
            "devices": sec.list_devices(),
        })
    elif a.setup_uinput:
        res = desk.setup_uinput_permission()
        _out({
            **desk.phone_status(res.get("message") or ""),
            "ok": bool(res.get("ok")),
            "uinput_ready": bool(res.get("uinput_ready")),
            "bridge": srv.bridge_info(),
            "pair_requests": sec.pending_pair_requests(),
            "devices": sec.list_devices(),
        })
    elif a.adb_pair_services:
        _out({"ok": True, "services": desk.adb_pairing_services()})
    elif a.adb_pair:
        res = desk.pair_wireless_adb(a.adb_pair[0], a.adb_pair[1])
        _out({
            **desk.phone_status(res.get("action_message") or res.get("error") or ""),
            "ok": bool(res.get("ok")),
            "adb_paired": bool(res.get("adb_paired")),
            "bridge": srv.bridge_info(),
            "pair_requests": sec.pending_pair_requests(),
            "devices": sec.list_devices(),
        })
    elif a.phone_reply:
        key, text = a.phone_reply[0].strip(), a.phone_reply[1].strip()
        res = srv.local_api_post("/api/v1/phone/reply", {"key": key, "text": text})
        if res is None:
            res = desk.queue_phone_reply(key, text)
        if res.get("ok"):
            from . import common as qc
            qc.notify("Reply sent", text[:120])
        _out(res)
    elif a.vault_devices:
        _out({"ok": True, "devices": sec.list_devices()})
    elif a.vault_revoke:
        _out({"ok": True, "removed": sec.revoke_devices(a.vault_revoke), "devices": sec.list_devices()})
    elif a.pair_requests:
        _out({"ok": True, "requests": sec.pending_pair_requests()})
    elif a.pair_approve or a.pair_deny:
        res = sec.decide_pair_request(a.pair_approve or a.pair_deny, approve=bool(a.pair_approve))
        sec.audit("desktop", "PAIR_APPROVED" if a.pair_approve else "PAIR_DENIED", a.pair_approve or a.pair_deny)
        _out({**res, **desk.phone_status(), "bridge": srv.bridge_info(), "pair_requests": sec.pending_pair_requests(),
              "devices": sec.list_devices()})
    elif a.vault_revoke_all:
        _out({"ok": True, "removed": sec.revoke_devices()})
    else:
        _out(srv.bridge_info())


if __name__ == "__main__":
    main()
