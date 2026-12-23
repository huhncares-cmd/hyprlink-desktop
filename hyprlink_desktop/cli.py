"""CLI entry point for `hyprlink` (supports clean subcommands and 100% legacy flags)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from . import common as qc
from . import config
from . import desktop as desk
from . import security as sec
from . import server as srv
from .version import VERSION


def _out(data) -> None:
    print(json.dumps(data, ensure_ascii=False))


def _phone_bundle(extra: dict | None = None, message: str = "") -> dict:
    return {
        **desk.phone_status(message),
        **(extra or {}),
        "bridge": srv.bridge_info(),
        "pair_requests": sec.pending_pair_requests(),
        "devices": sec.list_devices(),
        # A desktop shell can watch this file to follow the assistant switch right away
        "ai_switch_file": str(config.state_overrides_path()),
    }


def _translate_subcommand(argv: list[str]) -> list[str]:
    """Translates modern subcommands into canonical flags so one parser handles both cleanly."""
    if not argv or argv[0].startswith("-"):
        return argv
    cmd, rest = argv[0], argv[1:]
    simple = {
        "serve": "--serve",
        "gui": "--gui",
        "tray": "--tray",
        "start": "--daemon",
        "stop": "--stop",
        "restart": "--restart",
        "toggle": "--toggle",
        "info": "--info",
        "status": "--info",
        "logout-all": "--logout-all",
        "setup-uinput": "--setup-uinput",
    }
    if cmd in simple:
        return [simple[cmd], *rest]
    sub = rest[0] if rest else ""
    if cmd == "ai":
        return {"on": ["--ai-enable"], "enable": ["--ai-enable"], "off": ["--ai-disable"], "disable": ["--ai-disable"], "toggle": ["--ai-toggle"]}.get(sub, ["--info"])
    if cmd == "pair":
        if sub == "qr":
            return ["--pair-qr"]
        if sub == "approve" and len(rest) >= 2:
            return ["--pair-approve", rest[1]]
        if sub == "deny" and len(rest) >= 2:
            return ["--pair-deny", rest[1]]
        return ["--pair-requests"]
    if cmd == "devices":
        if sub == "revoke" and len(rest) >= 2:
            return ["--vault-revoke", rest[1]]
        if sub == "revoke-all":
            return ["--vault-revoke-all"]
        return ["--vault-devices"]
    if cmd == "phone":
        if sub in ("ping", "clipboard"):
            return ["--phone-ping"] if sub == "ping" else ["--phone-send-clipboard"]
        if sub in ("share", "scrcpy"):
            flag = "--phone-share-file" if sub == "share" else "--phone-scrcpy"
            return [flag, *(rest[1:2])]
        return ["--phone-status"]
    if cmd == "adb":
        return ["--adb-pair", rest[1], rest[2]] if (sub == "pair" and len(rest) >= 3) else ["--adb-pair-services"]
    if cmd == "clipboard":
        if sub == "clear":
            return ["--clipboard-clear"]
        if sub in ("select", "pin", "delete") and len(rest) >= 2:
            return [f"--clipboard-{sub}", rest[1]]
        return ["--clipboard-list"]
    return argv


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hyprlink",
        description="HyprLink Desktop daemon & CLI (HTTPS/TLS bridge for Hyprland + Android)",
    )
    p.add_argument("--version", action="version", version=f"hyprlink-desktop {VERSION}")
    p.add_argument("--gui", action="store_true", help="open the Qt6/QML desktop app")
    p.add_argument("--page", default="", help="with --gui, open a specific page (overview, clipboard, assistant, settings)")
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
    p.add_argument("--phone-reply", nargs=2, metavar=("KEY", "TEXT"), help="send an inline reply to a phone notification (other local users can see the text; see --phone-reply-stdin)")
    p.add_argument("--phone-reply-stdin", action="store_true", help='like --phone-reply, reads {"key": ..., "text": ...} from stdin')
    p.add_argument("--vault-devices", action="store_true", help="list paired phones")
    p.add_argument("--vault-revoke", metavar="DEVICE_ID", help="unpair one phone")
    p.add_argument("--pair-requests", action="store_true", help="list pending pairing requests")
    p.add_argument("--pair-qr", action="store_true", help="start a single-use QR pairing session")
    p.add_argument("--pair-approve", metavar="REQUEST_ID")
    p.add_argument("--pair-deny", metavar="REQUEST_ID")
    p.add_argument("--vault-lock", action="store_true", help="lock all active Vault sessions")
    p.add_argument("--vault-revoke-all", action="store_true")
    p.add_argument("--module-path", action="store_true", help="print the directory that holds the hyprlink_desktop package")
    return p


def _handle_daemon_cmd(a: argparse.Namespace) -> bool:
    if a.serve:
        srv.serve(port_override=a.port, host_override=a.host)
    elif a.daemon:
        _out(srv.start_daemon())
    elif a.restart:
        srv.stop_daemon(disable=False)
        _out(srv.start_daemon(force=True))
    elif a.stop:
        _out(srv.stop_daemon(disable=True))
    elif a.toggle:
        running = srv.is_running(int(sec.load_config().get("port", sec.DEFAULT_PORT)))
        _out(srv.stop_daemon(disable=True) if running else srv.start_daemon(force=True))
    elif a.logout_all:
        res = srv.local_api_post("/api/v1/auth/logout", {"everywhere": True})
        if not (isinstance(res, dict) and res.get("ok")):
            sec.logout_all_sessions()
        _out(srv.bridge_info())
    elif a.ai_enable or a.ai_disable or a.ai_toggle:
        new_val = True if a.ai_enable else False if a.ai_disable else (not config.ai_enabled())
        _out(_phone_bundle(config.set_ai_enabled(new_val)))
    elif a.kde_pair is not None:
        info = srv.start_daemon()
        _out({**info, "kde_push": desk.kde_push(a.kde_pair, url=info["base_url"], ping="HyprLink ready")})
    elif a.kde_ask:
        reply = (srv.run_agent(["--send-stdin"], timeout=240, stdin_data=a.kde_ask).get("history") or [{}])[-1].get("text", "")
        _out({"ok": True, "reply": reply, "kde_push": desk.kde_push(text=reply[:1800], ping="Reply from assistant")})
    else:
        return False
    return True


def _handle_clipboard_cmd(a: argparse.Namespace) -> bool:
    if a.clipboard_list:
        _out({"ok": True, "text": desk.read_clipboard(), "history": desk.clipboard_history()})
    elif a.clipboard_select:
        entry = next((e for e in desk.clipboard_history() if e["id"] == a.clipboard_select), None)
        if entry:
            desk.write_clipboard(entry["text"])
        _out({"ok": True, "history": desk.clipboard_history()})
    elif a.clipboard_pin or a.clipboard_delete or a.clipboard_clear:
        action = "pin" if a.clipboard_pin else "delete" if a.clipboard_delete else "clear"
        _out({"ok": True, "history": desk.clipboard_action(action, a.clipboard_pin or a.clipboard_delete or "")})
    else:
        return False
    return True


def _read_reply_payload() -> tuple[str, str]:
    try:
        data = json.loads(qc.read_private_payload())
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return "", ""
    return str(data.get("key") or ""), str(data.get("text") or "")


def _handle_phone_cmd(a: argparse.Namespace) -> bool:
    if a.phone_status:
        _out(_phone_bundle())
    elif a.phone_send_clipboard:
        _out({**desk.phone_send_clipboard(), "bridge": srv.bridge_info()})
    elif a.phone_share_file is not None:
        _out({**desk.phone_share_file(a.phone_share_file), "bridge": srv.bridge_info()})
    elif a.phone_ping:
        _out({**desk.phone_ping(), "bridge": srv.bridge_info(), "pair_requests": sec.pending_pair_requests(), "devices": sec.list_devices()})
    elif a.phone_scrcpy is not None:
        res = desk.launch_scrcpy(a.phone_scrcpy)
        _out(_phone_bundle({"scrcpy_ok": bool(res.get("ok")), "adb_missing": bool(res.get("adb_missing"))}, res.get("action_message") or res.get("error") or ""))
    elif a.setup_uinput:
        res = desk.setup_uinput_permission()
        _out(_phone_bundle({"ok": bool(res.get("ok")), "uinput_ready": bool(res.get("uinput_ready"))}, res.get("message") or ""))
    elif a.adb_pair_services:
        _out({"ok": True, "services": desk.adb_pairing_services()})
    elif a.adb_pair:
        res = desk.pair_wireless_adb(a.adb_pair[0], a.adb_pair[1])
        _out(_phone_bundle({"ok": bool(res.get("ok")), "adb_paired": bool(res.get("adb_paired"))}, res.get("action_message") or res.get("error") or ""))
    elif a.phone_reply or a.phone_reply_stdin:
        key, text = a.phone_reply or _read_reply_payload()
        key, text = key.strip(), text.strip()
        res = srv.local_api_post("/api/v1/phone/reply", {"key": key, "text": text})
        if res is None:
            dev, phone_key = desk.resolve_notification_target(key, caller_device="", is_local=True) or ("", key)
            res = desk.queue_phone_reply(phone_key, text, device_id=dev)
        if res.get("ok"):
            qc.notify("Reply sent", text[:120])
        _out(res)
    else:
        return False
    return True


def _handle_vault_cmd(a: argparse.Namespace) -> bool:
    if a.vault_devices:
        _out({"ok": True, "devices": sec.list_devices()})
    elif a.vault_revoke:
        res = srv.local_api_post("/api/v1/vault/revoke", {"device_id": a.vault_revoke})
        removed = int(res.get("removed") or 0) if (isinstance(res, dict) and res.get("ok")) else sec.revoke_devices(a.vault_revoke)
        _out({"ok": True, "removed": removed, "devices": sec.list_devices()})
    elif a.vault_revoke_all:
        res = srv.local_api_post("/api/v1/vault/revoke", {"device_id": "__all__"})
        removed = int(res.get("removed") or 0) if (isinstance(res, dict) and res.get("ok")) else sec.revoke_devices()
        _out({"ok": True, "removed": removed})
    elif a.vault_lock:
        res = srv.local_api_post("/api/v1/vault/lock", {})
        if isinstance(res, dict) and res.get("ok"):
            locked = 1
        else:
            locked = sec.lock_all_vaults()
        _out({"ok": True, "locked": locked})
    elif a.pair_qr:
        sess = sec.create_pairing_session()
        if sys.stdout.isatty():
            from . import qr

            print(qr.to_ascii(sess["uri"]))
            print(f"\nURI: {sess['uri']}\nExpires in {sess['expires_in']}s")
        else:
            _out(sess)
    elif a.pair_requests:
        _out({"ok": True, "requests": sec.pending_pair_requests()})
    elif a.pair_approve or a.pair_deny:
        rid = a.pair_approve or a.pair_deny
        res = sec.decide_pair_request(rid, approve=bool(a.pair_approve))
        desk.dismiss_pair_notification(rid)
        sec.audit("desktop", "PAIR_APPROVED" if a.pair_approve else "PAIR_DENIED", rid)
        _out(_phone_bundle(res))
    else:
        return False
    return True


def main(argv: list[str] | None = None) -> None:
    if os.environ.get("HYPRLINK_DEBUG", "").strip().lower() in ("1", "true", "yes"):
        logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(name)s [%(levelname)s] %(message)s")
    raw = list(sys.argv[1:] if argv is None else argv)
    a = _build_parser().parse_args(_translate_subcommand(raw))

    if a.module_path:
        print(Path(__file__).resolve().parent.parent)
        return
    if a.gui:
        from .gui import run_gui

        raise SystemExit(run_gui(open_send_file=a.send_file, initial_page=a.page))
    if a.tray:
        from .tray import run_tray

        raise SystemExit(run_tray())

    for handler in (_handle_daemon_cmd, _handle_clipboard_cmd, _handle_phone_cmd, _handle_vault_cmd):
        if handler(a):
            return
    _out(srv.bridge_info())


if __name__ == "__main__":
    main()
