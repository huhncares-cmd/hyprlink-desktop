"""Clipboard, sharing, phone notifications, scrcpy, calendar, terminal, and file routes."""

from __future__ import annotations

import base64
import errno
import json
import logging
import re
import subprocess

from .. import common as qc
from .. import config
from .. import desktop as desk
from .. import policy as pol
from .. import security as sec
from .. import terminal as term
from . import Request, route
from ..i18n import tr, tr_pc

logger = logging.getLogger(__name__)


@route("GET", "/api/v1/calendar", access="module", module="quick_actions", capability="calendar.read")
def calendar(r: Request):
    cmd = config.calendar_agent_cmd()
    if not cmd:
        return 503, {"ok": False, "error": "Calendar integration is not configured."}
    out = subprocess.run([*cmd, "--status"], capture_output=True, text=True, timeout=25, env=qc.wayland_env()).stdout
    return json.loads(out or "{}")


@route("POST", "/api/v1/calendar/event", access="module", module="quick_actions", capability="calendar.write")
def calendar_event(r: Request):
    cmd = config.calendar_agent_cmd()
    if not cmd:
        return 503, {"ok": False, "error": "Calendar integration is not configured."}
    payload = json.dumps({k: str(r.body.get(k) or "")[:200] for k in ("title", "date", "start", "end", "location")})
    # Event details are private: hand them over on stdin ("-"), never in argv (/proc/<pid>/cmdline).
    out = subprocess.run(
        [*cmd, "--add-event", "-"], input=payload, capture_output=True, text=True, timeout=20, env=qc.wayland_env()
    ).stdout
    return json.loads(out or "{}")


@route("GET", "/api/v1/clipboard", access="module", module="clipboard", capability="clipboard.read")
def clipboard(r: Request):
    item = desk.read_clipboard_item()
    history = desk.clipboard_history()
    text = str(item.get("text") or "") if item.get("kind") == "text" else ""
    if item.get("kind") == "text" and not text and history:
        first = history[0]
        if first.get("kind", "text") == "text":
            text = str(first.get("text") or "")
            item = {"kind": "text", "mime": "text/plain", "text": text}
        else:
            item = {k: v for k, v in first.items() if k != "path"}
    else:
        item = {k: v for k, v in item.items() if k != "path"}
    return {
        "ok": True,
        "text": text,
        "item": item,
        "history": [{k: v for k, v in h.items() if k != "path"} for h in history],
    }


@route("GET", "/api/v1/clipboard/media", access="module", module="clipboard", capability="clipboard.media")
def clipboard_media(r: Request):
    found = desk.clipboard_media_meta(r.q("id"))
    if not found:
        return 404, {"ok": False, "error": tr("This item is no longer available")}
    path, mime, name, kind = found
    if kind == "file":
        deny = pol.check_module_and_vault(r.auth, r.policy, r.h.headers, r.body, dynamic_module="files")
        if deny is not None:
            return deny
    out_mime, extra_headers = desk.safe_media_response_headers(mime, name)
    r.h.send_bytes(200, path.read_bytes(), out_mime, extra_headers)


@route("POST", "/api/v1/clipboard", access="module", module="clipboard", capability="clipboard.write", max_body=48 * 1024 * 1024)
def clipboard_set(r: Request):
    action = str(r.b("action") or "")
    if action in ("pin", "delete", "clear"):
        return {
            "ok": True,
            "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_action(action, str(r.b("id") or ""))],
        }
    if r.b("data_base64"):
        raw_mime = desk.sanitize_mime(str(r.b("mime") or "application/octet-stream"))
        if raw_mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
            deny = pol.check_module_and_vault(r.auth, r.policy, r.h.headers, r.body, dynamic_module="files")
            if deny is not None:
                return deny
        try:
            raw = base64.b64decode(str(r.b("data_base64")), validate=True)
        except ValueError:
            return 400, {"ok": False, "error": "Invalid media payload"}
        res = desk.write_clipboard_media(
            raw,
            raw_mime,
            str(r.b("filename") or ""),
            source="phone",
        )
        if not res.get("ok"):
            return 400, res
        if r.b("notify", False):
            qc.notify(tr_pc("Copied from phone"), str(res["item"].get("filename") or tr_pc("File")))
        return {
            "ok": True,
            "item": {k: v for k, v in res["item"].items() if k != "path"},
            "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_history()],
        }
    text = str(r.b("text") or "")
    if not text:
        return 400, {"ok": False, "error": tr("The clipboard is empty")}
    desk.write_clipboard(text, source="phone")
    if r.b("notify", False) and text.strip():
        qc.notify(tr_pc("Copied from phone"), text[:180])
    return {
        "ok": True,
        "text": text,
        "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_history()],
    }


@route("POST", "/api/v1/share", access="module", module="files", capability="files.share", max_body=48 * 1024 * 1024)
def share(r: Request):
    result: dict = {"ok": True}
    open_after = bool(r.b("open_on_desktop", False))
    if r.b("data_base64"):
        try:
            raw_bytes = base64.b64decode(str(r.b("data_base64")), validate=True)
        except ValueError:
            return 400, {"ok": False, "error": "Invalid base64 file payload"}
        dest = desk.save_incoming_file(str(r.b("filename") or ""), raw_bytes)
        result.update(saved_file=str(dest), filename=dest.name)
        qc.notify(tr_pc("File received from phone"), f"{dest.name} → {dest.parent}")
        if open_after:
            desk.xdg_open(str(dest))
    text = str(r.b("text") or "").strip()
    if text:
        if pol.feature_allowed(r.auth, "clipboard"):
            desk.write_clipboard(text, source="phone")
        url = next((w for w in text.split() if w.startswith(("https://", "http://"))), "")
        if open_after and url:
            if desk.xdg_open(url):
                result["opened"] = url
        subject = str(r.b("subject") or "")
        qc.notify(tr_pc("Received from phone") + (f": {subject}" if subject else ""), text[:220])
    return result


@route("GET", "/api/v1/push/file", access="module", module="files", capability="files.pull")
def push_file(r: Request):
    path = desk.pushed_file(r.q("id"))
    if not path:
        return 404, {"ok": False, "error": tr("This file is no longer available")}
    with desk.pushed_file_transfer(r.q("id")) as transfer:
        transfer.done = r.h.send_file(path)


@route("POST", "/api/v1/phone/notification", access="module", module="notifications", capability="notifications.ingest")
def phone_notification(r: Request):
    dev = "" if r.auth.is_local else r.auth.device_id
    return desk.handle_phone_notification(r.body, device_id=dev, device_name=sec.device_name(dev))


@route("GET", "/api/v1/phone/notifications", access="module", module="notifications", capability="notifications.read")
def phone_notifications_list(r: Request):
    # A phone only ever sees what it sent itself: OTPs from another paired device stay private.
    return {"ok": True, "notifications": desk.phone_notifications(None if r.auth.is_local else r.auth.device_id)}


def _notification_target(r: Request) -> tuple[str, str] | None:
    return desk.resolve_notification_target(str(r.b("key") or ""), caller_device=r.auth.device_id, is_local=r.auth.is_local)


_FOREIGN_NOTIFICATION = (403, {"ok": False, "error": "This notification belongs to another paired device."})


@route("POST", "/api/v1/phone/scrcpy", access="module", module="scrcpy", capability="scrcpy.launch")
def phone_scrcpy(r: Request):
    return desk.launch_scrcpy(str(r.b("package") or ""), str(r.b("app_name") or ""))


@route("POST", "/api/v1/phone/reply", access="module", module="notifications", capability="notifications.reply")
def phone_reply(r: Request):
    target = _notification_target(r)
    if target is None:
        return _FOREIGN_NOTIFICATION
    return desk.queue_phone_reply(target[1], str(r.b("text") or ""), device_id=target[0])


@route("POST", "/api/v1/phone/action", access="module", module="notifications", capability="notifications.action")
def phone_action(r: Request):
    try:
        idx = int(r.b("index", -1))
    except (TypeError, ValueError):
        idx = -1
    target = _notification_target(r)
    if target is None:
        return _FOREIGN_NOTIFICATION
    return desk.queue_phone_action(target[1], idx, device_id=target[0])


@route("POST", "/api/v1/phone/dismiss", access="module", module="notifications", capability="notifications.dismiss")
def phone_dismiss(r: Request):
    target = _notification_target(r)
    if target is None:
        return _FOREIGN_NOTIFICATION
    return desk.queue_phone_dismiss(target[1], device_id=target[0])


@route("POST", "/api/v1/phone/copy-code", access="module", module="notifications", capability="notifications.action")
def phone_copy_code(r: Request):
    """Desktop window only: runs in the daemon so its clipboard watcher does not record the code."""
    if not r.auth.is_local:
        return _FOREIGN_NOTIFICATION
    ref = str(r.b("key") or "")
    code = next((str(n.get("otp") or "") for n in desk.phone_notifications() if n.get("ref") == ref), "")
    if not code:
        return {"ok": False, "error": tr("This code is no longer available")}
    desk.write_clipboard(code, record_history=False)
    return {"ok": True}


@route("GET", "/api/v1/phone/actions/wait", access="module", module="notifications", capability="notifications.wait")
def phone_actions_wait(r: Request):
    try:
        timeout = float(r.q("timeout", "25"))
    except ValueError:
        timeout = 25.0
    cmds = desk.wait_phone_commands(
        timeout,
        is_authorized=lambda: pol.is_stream_authorized(r.auth, r.policy),
        device_id="" if r.auth.is_local else r.auth.device_id,
    )
    if cmds is None:
        return 401, {"ok": False, "error": tr("This phone is no longer signed in")}
    return {"ok": True, "commands": cmds}


def _term(r: Request):
    sess = term.get(str(r.b("id") or r.q("id")), device_id=r.auth.device_id)
    return sess if sess and sess.alive else None


@route("POST", "/api/v1/term/open", access="module", module="terminal", capability="terminal.open")
def term_open(r: Request):
    try:
        cols = int(r.b("cols") or 80)
        rows = int(r.b("rows") or 24)
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "Invalid terminal dimensions"}
    existing = term.get(str(r.b("id") or ""), device_id=r.auth.device_id)
    sess = term.open_session(
        cols,
        rows,
        str(r.b("id") or ""),
        device_id=r.auth.device_id,
    )
    if sess is not existing:
        sec.audit(r.ip, "TERMINAL_OPENED", sess.id)
    return {"ok": True, **sess.info()}


@route("GET", "/api/v1/term/stream", access="module", module="terminal", capability="terminal.stream")
def term_stream(r: Request):
    sess = term.get(r.q("id"), device_id=r.auth.device_id)
    if not sess:
        return 404, {"ok": False, "error": tr("The terminal was closed")}
    try:
        offset = max(0, int(r.q("offset", "0")))
    except ValueError:
        offset = 0
    h = r.h
    h.close_connection = True
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Connection", "close")
    h.end_headers()
    try:
        while pol.is_stream_authorized(r.auth, r.policy):
            data, offset = sess.read(offset, 5)
            if not pol.is_stream_authorized(r.auth, r.policy):
                break
            if data:
                h.wfile.write(f'data: {{"o": {offset}, "d": "{base64.b64encode(data).decode()}"}}\n\n'.encode())
            elif not sess.alive:
                h.wfile.write(f'data: {{"exit": {sess.exit_code if sess.exit_code is not None else 0}}}\n\n'.encode())
                h.wfile.flush()
                break
            else:
                h.wfile.write(b": ping\n\n")
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass


@route("POST", "/api/v1/term/input", access="module", module="terminal", capability="terminal.input")
def term_input(r: Request):
    sess = _term(r)
    if not sess:
        return 404, {"ok": False, "error": tr("The terminal was closed")}
    if not sess.write(str(r.b("data") or "")):
        return 413, {"ok": False, "error": tr("This is too large to send")}
    return {"ok": True}


@route("POST", "/api/v1/term/resize", access="module", module="terminal", capability="terminal.resize")
def term_resize(r: Request):
    sess = _term(r)
    if not sess:
        return 404, {"ok": False, "error": tr("The terminal was closed")}
    try:
        cols = int(r.b("cols") or 80)
        rows = int(r.b("rows") or 24)
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "Invalid terminal dimensions"}
    sess.resize(cols, rows)
    return {"ok": True}


@route("POST", "/api/v1/term/close", access="module", module="terminal", capability="terminal.close")
def term_close(r: Request):
    closed = term.close_session(str(r.b("id") or ""), device_id=r.auth.device_id)
    if closed:
        sec.audit(r.ip, "TERMINAL_CLOSED", str(r.b("id")))
    return {"ok": True, "closed": closed}


@route("GET", "/api/v1/files", access="module", module="files", capability="files.list")
def files(r: Request):
    return desk.list_directory(r.q("dir"), show_hidden=r.q("hidden").lower() in ("1", "true", "yes"))


@route("GET", "/api/v1/files/download", access="module", module="files", capability="files.download")
def file_download(r: Request):
    path = desk.safe_user_path(r.q("path"))
    if not path or not path.is_file():
        return 404, {"ok": False, "error": tr("This file doesn't exist or is blocked")}
    r.h.send_file(path)


@route("POST", "/api/v1/files/upload", access="module", module="files", capability="files.upload", max_body=48 * 1024 * 1024)
def file_upload(r: Request):
    if r.b("data_base64"):
        try:
            data = base64.b64decode(str(r.b("data_base64")), validate=True)
        except ValueError:
            return 400, {"ok": False, "error": "Invalid base64 file payload"}
    else:
        data = str(r.b("text") or "").encode()
    dest = desk.save_incoming_file(str(r.b("filename") or ""), data)
    qc.notify(tr_pc("File received from phone"), f"{dest.name} ({len(data):,} B) → {dest.parent}")
    if r.b("open_on_desktop") or r.b("open"):
        desk.xdg_open(str(dest))
    return {"ok": True, "filename": dest.name, "path": str(dest), "size": len(data)}


def _upload_error(exc: OSError) -> tuple[int, dict]:
    if isinstance(exc, desk.NoSpace) or exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return 507, {"ok": False, "error": tr("There is not enough space on the PC")}
    logger.warning("Couldn't store a file from the phone: %s", exc)
    return 500, {"ok": False, "error": tr("The PC couldn't save the file")}


@route("GET", "/api/v1/files/stream", access="module", module="files", capability="files.upload")
def file_stream_state(r: Request):
    """How much of an upload has arrived. The phone asks before it sends a file or the rest of it."""
    if not desk.valid_upload(r.q("id"), r.q("size")):
        return 400, {"ok": False, "error": "Invalid upload"}
    if saved := desk.finished_upload(r.auth.device_id, r.q("id"), int(r.q("size"))):
        return {"ok": True, "offset": int(r.q("size")), "filename": saved.name, "path": str(saved)}
    try:
        return {"ok": True, "offset": desk.upload_offset(r.auth.device_id, r.q("id"), int(r.q("size")))}
    except OSError as exc:
        return _upload_error(exc)


@route("POST", "/api/v1/files/stream", access="module", module="files", capability="files.upload", raw_body=True)
def file_stream(r: Request):
    """Takes a file as it is, from `offset` on. Everything else is in the address."""
    if not desk.valid_upload(r.q("id"), r.q("size")) or not r.q("offset").isdigit():
        return 400, {"ok": False, "error": "Invalid upload"}
    size, name = int(r.q("size")), r.q("name")
    try:
        dest = desk.receive_upload(r.auth.device_id, r.q("id"), size, int(r.q("offset")), r.h.body_chunks(), name)
    except ConnectionError:
        raise
    except OSError as exc:
        return _upload_error(exc)
    if dest is None:
        return 409, {"ok": False, "incomplete": True, "error": tr("The transfer was interrupted")}
    # Several files are announced once, with the last one.
    count = int(r.q("count")) if re.fullmatch(r"\d{1,4}", r.q("count")) else 1
    if count > 1:
        qc.notify(tr_pc("{count} files received from phone", count=count), str(dest.parent))
    elif count:
        qc.notify(tr_pc("File received from phone"), f"{dest.name} → {dest.parent}")
    if r.q("open") == "1":
        desk.xdg_open(str(dest))
    return {"ok": True, "filename": dest.name, "path": str(dest), "size": size}


@route("POST", "/api/v1/files/open", access="module", module="files", capability="files.open")
def file_open(r: Request):
    target = str(r.b("path") or r.b("url") or "").strip()
    if not target.startswith(("https://", "http://")):
        path = desk.safe_user_path(target)
        if not path or not path.exists():
            return 403, {"ok": False, "error": tr("Only links and files in your home folder can be opened")}
        target = str(path)
    if not desk.xdg_open(target):
        return 403, {"ok": False, "error": tr("Programs can't be opened from the phone")}
    return {"ok": True, "opened": target}
