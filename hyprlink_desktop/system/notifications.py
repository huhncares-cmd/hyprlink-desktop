"""Android -> Desktop notifications, 2FA OTP extraction, interactive inline reply, and command queue."""

from __future__ import annotations

import json
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from .. import clipboard as clip
from .. import common as qc
from .. import config
from .. import i18n
from ..i18n import tr_pc
from ..session_bus import REPLY, Toast
from .phone import _queue_push, launch_scrcpy

_NOTIF_LOCK = threading.Lock()
_NOTIF_RECENT: dict[str, float] = {}
_NOTIF_SEEN_EVENTS: dict[str, float] = {}
_NOTIF_TOASTS: list[dict] = []  # popups that still listen for a click, oldest first
_NOTIF_TOASTS_MAX = 12
_TOAST_WAIT_S = 90.0
_TOAST_WAIT_REPLY_S = 600.0  # with a text field inside: nobody should type into a dead popup
_NOTIF_SEM = threading.BoundedSemaphore(16)
_NOTIF_EVENT_TTL_S = 12 * 3600.0
_NOTIF_EVENT_MAX = 400
_NOTIF_RECENT_MAX = 256
_OTP_STRICT_RE = re.compile(r"^\d{4,8}$")
_SAFE_KEY_RE = re.compile(r"[^\w.|/@+-]+")
_OTP_CONTEXT_RE = re.compile(
    r"(?:code|otp|tan|pin|passcode|token|verifizier|bestätig|sicherheit|login|anmeld|einmal|2fa|auth)",
    re.IGNORECASE,
)
_OTP_DIGITS_RE = re.compile(r"\b(\d{4,8}|\d{3}[-\s]\d{3})\b")

_ACTION_COND = threading.Condition()
_PHONE_ACTION_QUEUE: list[dict] = []
_ACTION_WAITERS: dict[str, int] = {}
_DEVICE_ID_RE = re.compile(r"^[0-9a-f]{1,32}$")


def _notifs_path() -> Path:
    return qc.runtime_path("phone-notifs.json")


def phone_notifications(device_id: str | None = None) -> list[dict]:
    """Stored phone notifications; with `device_id`, only those that device sent."""
    if not config.phone_notifications_enabled():
        _notifs_path().unlink(missing_ok=True)  # switched off: also what came before is nobody's business
        return []
    items = qc.read_json(_notifs_path(), [])
    if not isinstance(items, list):
        return []
    items = [x for x in items if isinstance(x, dict)]
    if device_id is None:
        return items
    return [x for x in items if str(x.get("device_id") or "") == device_id]


def notification_ref(device_id: str, key: str) -> str:
    """Desktop-side handle for one phone notification: `<device_id>:<key>`.

    Sanitized Android keys never contain ':', so the split is unambiguous even when two
    phones post the same key.
    """
    return f"{device_id}:{key}" if device_id else key


def split_notification_ref(ref: str) -> tuple[str, str]:
    dev, sep, key = (ref or "").strip().partition(":")
    if sep and _DEVICE_ID_RE.fullmatch(dev) and key:
        return dev, key
    return "", (ref or "").strip()


def resolve_notification_target(ref: str, *, caller_device: str, is_local: bool) -> tuple[str, str] | None:
    """Maps a reply/action/dismiss request to (target device, phone key), or None if not allowed.

    Local callers (desktop popups, CLI, GUI) may address any paired phone. A phone may only
    act on notifications it sent itself, never on another paired device's.
    """
    dev, key = split_notification_ref(ref)
    if not key:
        return None
    if is_local:
        if not dev:
            dev = next((str(x.get("device_id") or "") for x in phone_notifications() if x.get("key") == key), "")
        return dev, key
    if dev and dev != caller_device:
        return None
    return caller_device, key


def clear_phone_notifications() -> None:
    with _NOTIF_LOCK:
        qc.write_json(_notifs_path(), [])


def forget_phone_notification(key: str, *, device_id: str = "") -> None:
    """Removes one notification from the stored list."""
    with _NOTIF_LOCK:
        items = phone_notifications()
        left = [x for x in items if not (x.get("key") == key and (not device_id or str(x.get("device_id") or "") == device_id))]
        if len(left) != len(items):
            qc.write_json(_notifs_path(), left)


def extract_otp(title: str, text: str) -> str:
    combined = f"{title} {text}".strip()
    if not _OTP_CONTEXT_RE.search(combined):
        return ""
    m = _OTP_DIGITS_RE.search(combined)
    return re.sub(r"[-\s]", "", m.group(1)) if m else ""


def _has_waiter_locked(device_id: str) -> bool:
    if device_id:
        return _ACTION_WAITERS.get(device_id, 0) > 0
    return any(n > 0 for n in _ACTION_WAITERS.values())


def _enqueue_phone_command(cmd: dict, fallback_key: str = "", fallback_val=None, *, device_id: str = "") -> None:
    """Queues a command for the phone that owns the notification ('' = any phone, legacy)."""
    with _ACTION_COND:
        has_waiter = _has_waiter_locked(device_id)
        if has_waiter:
            _PHONE_ACTION_QUEUE.append({**cmd, "_device": device_id})
            if len(_PHONE_ACTION_QUEUE) > 32:
                del _PHONE_ACTION_QUEUE[:-32]
            _ACTION_COND.notify_all()
    if fallback_key and not has_waiter:
        _queue_push(f"{fallback_key}@{device_id}" if device_id else fallback_key, fallback_val)


def _take_commands_locked(device_id: str) -> list[dict]:
    mine = [c for c in _PHONE_ACTION_QUEUE if c.get("_device", "") in ("", device_id)]
    _PHONE_ACTION_QUEUE[:] = [c for c in _PHONE_ACTION_QUEUE if c not in mine]
    return [{k: v for k, v in c.items() if k != "_device"} for c in mine]


def wait_phone_commands(timeout: float = 25.0, *, is_authorized=None, device_id: str = "") -> list[dict] | None:
    """Long-poll for commands addressed to `device_id` (other phones' commands stay queued)."""
    deadline = time.monotonic() + max(1.0, min(30.0, float(timeout)))
    with _ACTION_COND:
        _ACTION_WAITERS[device_id] = _ACTION_WAITERS.get(device_id, 0) + 1
        try:
            while not any(c.get("_device", "") in ("", device_id) for c in _PHONE_ACTION_QUEUE):
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                if is_authorized is not None and not is_authorized():
                    return None
                _ACTION_COND.wait(timeout=min(2.0, rem))
            if is_authorized is not None and not is_authorized():
                return None
            return _take_commands_locked(device_id)
        finally:
            left = _ACTION_WAITERS.get(device_id, 1) - 1
            if left > 0:
                _ACTION_WAITERS[device_id] = left
            else:
                _ACTION_WAITERS.pop(device_id, None)


def queue_phone_open(key: str, package: str = "", *, device_id: str = "") -> bool:
    with _ACTION_COND:
        has_listener = _has_waiter_locked(device_id)
    if not key.strip() or not has_listener:
        return False
    _enqueue_phone_command({"type": "open", "key": key.strip(), "package": package.strip()}, device_id=device_id)
    return True


def queue_phone_reply(key: str, text: str, *, device_id: str = "") -> dict:
    if not key.strip() or not text.strip():
        return {"ok": False, "error": "key and text are required"}
    payload = {"key": key.strip(), "text": text.strip()}
    _enqueue_phone_command({"type": "reply", **payload}, "pending_reply", payload, device_id=device_id)
    return {"ok": True}


def queue_phone_action(key: str, index: int, *, device_id: str = "") -> dict:
    if not key.strip() or index < 0:
        return {"ok": False, "error": "key and valid index are required"}
    payload = {"key": key.strip(), "index": int(index)}
    _enqueue_phone_command({"type": "action", **payload}, "pending_notif_action", payload, device_id=device_id)
    return {"ok": True}


def queue_phone_dismiss(key: str, *, device_id: str = "") -> dict:
    if not key.strip():
        return {"ok": False, "error": "key is required"}
    forget_phone_notification(key.strip(), device_id=device_id)
    _enqueue_phone_command({"type": "dismiss", "key": key.strip()}, "pending_dismiss", key.strip(), device_id=device_id)
    return {"ok": True}


def _prompt_reply_text(app_name: str, header: str) -> str:
    qml_bin = shutil.which("qml6") or shutil.which("qml")
    qml_dir = Path(__file__).resolve().parent.parent / "qml"
    reply_qml = qml_dir / "ReplyPopup.qml"
    if qml_bin and reply_qml.is_file():
        from .. import theme as theme_mod

        env = qc.wayland_env()
        env["QT_QUICK_CONTROLS_STYLE"] = "Basic"
        env["QML_XHR_ALLOW_FILE_READ"] = "1"
        # The dialog returns the reply on stderr. Without a terminal Qt would write it to the
        # system journal instead: the text would be stored there and never reach the phone.
        env["QT_FORCE_STDERR_LOGGING"] = "1"
        # Sender and title go through a private 0600 file: arguments are readable for every local user.
        context_file = qc.runtime_path(f"reply-{secrets.token_hex(8)}.json")
        cmd = [
            qml_bin,
            "-I", str(qml_dir),
            "--qwindowtitle", "HyprLink Reply",
            str(reply_qml),
            "--",
            f"--context-file={context_file}",
            f"--language={i18n.pc_language()}",
            f"--theme={json.dumps(theme_mod.resolve_theme(), separators=(',', ':'))}",
        ]
        try:
            qc.write_json(context_file, {"app": app_name, "header": header})
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
            combined = f"{res.stdout}\n{res.stderr}"
            for line in combined.splitlines():
                idx = line.find("HYPRLINK_REPLY:")
                if idx >= 0:
                    return urllib.parse.unquote(line[idx + len("HYPRLINK_REPLY:"):]).strip()
            return ""
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            context_file.unlink(missing_ok=True)
    # These dialogs only take their text as arguments, so they show the app name but not the sender.
    if shutil.which("rofi"):
        res = qc.run(["rofi", "-dmenu", "-p", tr_pc("Reply ({app})", app=app_name), "-lines", "0"], input="", timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("kdialog"):
        res = qc.run(["kdialog", "--title", tr_pc("Reply ({app})", app=app_name), "--inputbox", tr_pc("Reply")], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("zenity"):
        res = qc.run(["zenity", "--entry", "--no-markup", "--title=" + tr_pc("Reply ({app})", app=app_name), "--text=" + tr_pc("Reply")], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    return ""


def _clean_text(raw, limit: int) -> str:
    return "".join(ch for ch in str(raw or "") if ch >= " " or ch == "\n").strip()[:limit]


def _clean_otp(raw) -> str:
    digits = re.sub(r"[-\s]+", "", str(raw or "").strip())
    return digits if _OTP_STRICT_RE.fullmatch(digits) else ""


def handle_phone_notification(payload: dict, *, device_id: str = "", device_name: str = "") -> dict:
    """Stores and shows one notification posted by the paired phone `device_id`."""
    raw_key = str(payload.get("key") or "").strip().replace("\x00", "")
    key = _SAFE_KEY_RE.sub("_", raw_key)[:96] or secrets.token_hex(6)
    pkg = _clean_text(payload.get("package"), 120)
    app_name = _clean_text(payload.get("app_name") or pkg or "Smartphone", 60) or "Smartphone"
    title = _clean_text(payload.get("title"), 160)
    text = _clean_text(payload.get("text"), 600)
    can_reply = bool(payload.get("can_reply", False))
    reply_title = _clean_text(payload.get("reply_title"), 40) or tr_pc("Reply")
    otp = _clean_otp(payload.get("otp")) or extract_otp(title, text)
    raw_actions = payload.get("actions") if isinstance(payload.get("actions"), list) else []
    actions: list[dict] = []
    for item in raw_actions:
        if not isinstance(item, dict):
            continue
        # Same control-character scrub as every other field: a NUL would make Popen raise ValueError.
        action_title = _clean_text(item.get("title"), 48).replace("\n", " ").strip()
        if not action_title:
            continue
        try:
            idx = int(item.get("index", -1))
        except (TypeError, ValueError):
            continue
        if idx >= 0:
            actions.append({"index": idx, "title": action_title})
    actions = actions[:5]
    try:
        when_ms = max(0, int(payload.get("when_ms") or 0))
    except (TypeError, ValueError):
        when_ms = 0
    if not title and not text:
        return {"ok": True, "ignored": True}
    if not config.phone_notifications_enabled():
        return {"ok": True, "muted": True, "otp": otp}

    device_name = _clean_text(device_name, 60).replace("\n", " ")
    ref = notification_ref(device_id, key)
    sig = f"{device_id}|{pkg}|{title}|{text}"
    event_sig = f"{sig}|{when_ms}" if when_ms > 0 else ""
    now = time.monotonic()
    with _NOTIF_LOCK:
        stale = [k for k, ts in _NOTIF_RECENT.items() if now - ts > 60.0]
        for k in stale:
            _NOTIF_RECENT.pop(k, None)

        if event_sig:
            stale_ev = [k for k, ts in _NOTIF_SEEN_EVENTS.items() if now - ts > _NOTIF_EVENT_TTL_S]
            for k in stale_ev:
                _NOTIF_SEEN_EVENTS.pop(k, None)
            if event_sig in _NOTIF_SEEN_EVENTS:
                return {"ok": True, "deduplicated": True, "otp": otp}

        existing = phone_notifications()
        for prev_item in existing:
            if not isinstance(prev_item, dict):
                continue
            same_content = (
                str(prev_item.get("device_id") or "") == device_id
                and str(prev_item.get("package") or "") == pkg
                and str(prev_item.get("title") or "") == title
                and str(prev_item.get("text") or "") == text
            )
            if not same_content:
                continue
            # Same active notification key with unchanged content (e.g. WhatsApp/Instagram silent re-post)
            if str(prev_item.get("key") or "") == key:
                prev_when = int(prev_item.get("when_ms") or 0)
                if when_ms == 0 or prev_when == 0 or prev_when == when_ms:
                    return {"ok": True, "deduplicated": True, "otp": otp}
            # Same exact message timestamp re-posted under a newly allocated notification key
            if when_ms > 0 and int(prev_item.get("when_ms") or 0) == when_ms:
                return {"ok": True, "deduplicated": True, "otp": otp}

        prev_ts = _NOTIF_RECENT.get(sig)
        if prev_ts is not None and now - prev_ts < 15.0:
            return {"ok": True, "deduplicated": True, "otp": otp}
        _NOTIF_RECENT[sig] = now
        if len(_NOTIF_RECENT) > _NOTIF_RECENT_MAX:
            oldest_r = sorted(_NOTIF_RECENT, key=_NOTIF_RECENT.__getitem__)[: len(_NOTIF_RECENT) - _NOTIF_RECENT_MAX]
            for k in oldest_r:
                _NOTIF_RECENT.pop(k, None)
        if event_sig:
            _NOTIF_SEEN_EVENTS[event_sig] = now
            if len(_NOTIF_SEEN_EVENTS) > _NOTIF_EVENT_MAX:
                oldest = sorted(_NOTIF_SEEN_EVENTS, key=_NOTIF_SEEN_EVENTS.__getitem__)[: len(_NOTIF_SEEN_EVENTS) - _NOTIF_EVENT_MAX]
                for k in oldest:
                    _NOTIF_SEEN_EVENTS.pop(k, None)

        entry = {
            "key": key,
            "ref": ref,
            "device_id": device_id,
            "device_name": device_name,
            "package": pkg,
            "app_name": app_name,
            "title": title,
            "text": text,
            "otp": otp,
            "can_reply": can_reply,
            "actions": actions,
            "when_ms": when_ms,
            "time": time.strftime("%H:%M"),
            "ts": time.time(),
        }
        items = [x for x in existing if not (x.get("key") == key and str(x.get("device_id") or "") == device_id)]
        items.insert(0, entry)
        qc.write_json(_notifs_path(), items[:20])

    def _show_interactive() -> None:
        header = f"{app_name}: {title}" if title and title.lower() != app_name.lower() else (title or app_name)
        body = text or title
        if otp:
            body = f"{body}\n{tr_pc('Code: {code}', code=otp)}"

        # The app name is the small top line in most notification daemons (and in Quickshell).
        source = f"HyprLink · {device_name}" if device_name else "HyprLink"
        buttons = [("default", tr_pc("Open on PC"))]
        hints = {"x-hyprlink-key": ref}
        # Most important first: GNOME shows only three buttons.
        if otp:
            buttons.append(("copy", tr_pc("Copy code {code}", code=otp)))
        if can_reply:
            buttons.append((REPLY, reply_title.lstrip("↩↪ ").strip() or tr_pc("Reply")))
            hints.update({"x-hyprlink-reply-key": ref, "x-hyprlink-reply-app": app_name})
        buttons += [(f"act_{act['index']}", act["title"]) for act in actions]
        buttons.append(("dismiss", tr_pc("Dismiss on phone")))
        toast = Toast(header[:120], body[:460], app_name=source, icon="phone", actions=buttons, hints=hints)
        popup = {"ref": ref, "toast": toast, "newest": True}
        with _NOTIF_LOCK:
            older = [p for p in _NOTIF_TOASTS if p["ref"] == ref]
            for p in older:
                p["newest"] = False
            # The next message of a chat must not cut off the reply to the one before. The title has
            # to be the same: some apps use one notification for everybody who writes.
            same_chat = [p for p in older if p["toast"].summary == toast.summary][-2:]
            outdated = [p for p in older if not any(p is s for s in same_chat)]
            alive = [p for p in _NOTIF_TOASTS if not any(p is o for o in outdated)]
            excess = max(0, len(alive) + 1 - _NOTIF_TOASTS_MAX)
            outdated += alive[:excess]
            _NOTIF_TOASTS[:] = [*alive[excess:], popup]
        for p in outdated:
            p["toast"].cancel()
        try:
            chosen = toast.wait(_TOAST_WAIT_REPLY_S if toast.inline_reply else _TOAST_WAIT_S) if toast.show() else ""
        finally:
            with _NOTIF_LOCK:
                _NOTIF_TOASTS[:] = [p for p in _NOTIF_TOASTS if p is not popup]

        # The phone only knows the newest notification of this key. "Approve" on an older popup
        # would approve something the user has not seen there.
        if not popup["newest"] and (chosen == "dismiss" or chosen.startswith("act_")):
            return
        if chosen in ("default", "open"):
            opened_exact = queue_phone_open(key, pkg, device_id=device_id)
            launch_scrcpy(pkg, app_name, open_via_phone=opened_exact)
        elif chosen == "copy" and otp:
            clip.write_clipboard(otp, record_history=False)
            qc.notify(tr_pc("Code copied"), tr_pc("You can now paste it"))
        elif chosen == REPLY and can_reply:
            reply_text = toast.reply_text.strip() or _prompt_reply_text(app_name, header)
            if reply_text:
                queue_phone_reply(key, reply_text, device_id=device_id)
                qc.notify(tr_pc("Reply sent"), tr_pc("To {app}: {text}", app=app_name, text=reply_text[:120]))
        elif chosen.startswith("act_"):
            try:
                idx = int(chosen[4:])
            except ValueError:
                return
            label = next((a["title"] for a in actions if a["index"] == idx), tr_pc("Action"))
            queue_phone_action(key, idx, device_id=device_id)
            qc.notify(app_name, tr_pc("Sent to phone: {action}", action=label))
        elif chosen == "dismiss":
            queue_phone_dismiss(key, device_id=device_id)

    def _bounded_interactive() -> None:
        if not _NOTIF_SEM.acquire(blocking=False):
            return
        try:
            _show_interactive()
        finally:
            _NOTIF_SEM.release()

    threading.Thread(target=_bounded_interactive, daemon=True).start()
    return {"ok": True, "otp": otp}
