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
from .phone import _queue_push, launch_scrcpy

_NOTIF_LOCK = threading.Lock()
_NOTIF_RECENT: dict[str, float] = {}
_NOTIF_SEEN_EVENTS: dict[str, float] = {}
_NOTIF_PROCS: dict[str, subprocess.Popen] = {}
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
_ACTION_WAITERS = 0


def _notifs_path() -> Path:
    return qc.runtime_path("phone-notifs.json")


def phone_notifications() -> list[dict]:
    items = qc.read_json(_notifs_path(), [])
    return items if isinstance(items, list) else []


def clear_phone_notifications() -> None:
    with _NOTIF_LOCK:
        qc.write_json(_notifs_path(), [])


def extract_otp(title: str, text: str) -> str:
    combined = f"{title} {text}".strip()
    if not _OTP_CONTEXT_RE.search(combined):
        return ""
    m = _OTP_DIGITS_RE.search(combined)
    return re.sub(r"[-\s]", "", m.group(1)) if m else ""


def _enqueue_phone_command(cmd: dict, fallback_key: str = "", fallback_val=None) -> None:
    with _ACTION_COND:
        has_waiter = _ACTION_WAITERS > 0
        if has_waiter:
            _PHONE_ACTION_QUEUE.append(cmd)
            if len(_PHONE_ACTION_QUEUE) > 32:
                del _PHONE_ACTION_QUEUE[:-32]
            _ACTION_COND.notify_all()
    if fallback_key and not has_waiter:
        _queue_push(fallback_key, fallback_val)


def wait_phone_commands(timeout: float = 25.0, *, is_authorized=None) -> list[dict] | None:
    global _ACTION_WAITERS
    deadline = time.monotonic() + max(1.0, min(30.0, float(timeout)))
    with _ACTION_COND:
        _ACTION_WAITERS += 1
        try:
            while not _PHONE_ACTION_QUEUE:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                if is_authorized is not None and not is_authorized():
                    return None
                _ACTION_COND.wait(timeout=min(2.0, rem))
            if is_authorized is not None and not is_authorized():
                return None
            cmds = list(_PHONE_ACTION_QUEUE)
            _PHONE_ACTION_QUEUE.clear()
            return cmds
        finally:
            _ACTION_WAITERS = max(0, _ACTION_WAITERS - 1)


def queue_phone_open(key: str, package: str = "") -> bool:
    with _ACTION_COND:
        has_listener = _ACTION_WAITERS > 0
    if not key.strip() or not has_listener:
        return False
    _enqueue_phone_command({"type": "open", "key": key.strip(), "package": package.strip()})
    return True


def queue_phone_reply(key: str, text: str) -> dict:
    if not key.strip() or not text.strip():
        return {"ok": False, "error": "key and text are required"}
    payload = {"key": key.strip(), "text": text.strip()}
    _enqueue_phone_command({"type": "reply", **payload}, "pending_reply", payload)
    return {"ok": True}


def queue_phone_action(key: str, index: int) -> dict:
    if not key.strip() or index < 0:
        return {"ok": False, "error": "key and valid index are required"}
    payload = {"key": key.strip(), "index": int(index)}
    _enqueue_phone_command({"type": "action", **payload}, "pending_notif_action", payload)
    return {"ok": True}


def queue_phone_dismiss(key: str) -> dict:
    if not key.strip():
        return {"ok": False, "error": "key is required"}
    _enqueue_phone_command({"type": "dismiss", "key": key.strip()}, "pending_dismiss", key.strip())
    return {"ok": True}


def _prompt_reply_text(app_name: str, header: str) -> str:
    qml_bin = shutil.which("qml6") or shutil.which("qml")
    qml_dir = Path(__file__).resolve().parent.parent / "qml"
    reply_qml = qml_dir / "ReplyPopup.qml"
    if qml_bin and reply_qml.is_file():
        from .. import theme as theme_mod

        env = qc.wayland_env()
        env["QT_QUICK_CONTROLS_STYLE"] = "Basic"
        cmd = [
            qml_bin,
            "-I", str(qml_dir),
            "--qwindowtitle", f"Reply ({app_name})",
            str(reply_qml),
            "--",
            f"--app={app_name}",
            f"--header={header}",
            f"--theme={json.dumps(theme_mod.resolve_theme(), separators=(',', ':'))}",
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
            combined = f"{res.stdout}\n{res.stderr}"
            for line in combined.splitlines():
                idx = line.find("HYPRLINK_REPLY:")
                if idx >= 0:
                    return urllib.parse.unquote(line[idx + len("HYPRLINK_REPLY:"):]).strip()
            return ""
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("rofi"):
        res = qc.run(["rofi", "-dmenu", "-p", f"Reply ({app_name})", "-lines", "0"], input="", timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("kdialog"):
        safe_hdr = header.lstrip("-") if header.startswith("-") else header
        res = qc.run(["kdialog", "--title", f"Reply ({app_name})", "--inputbox", safe_hdr or "Reply"], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("zenity"):
        res = qc.run(["zenity", "--entry", "--no-markup", f"--title=Reply ({app_name})", f"--text={header}"], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    return ""


def _clean_text(raw, limit: int) -> str:
    return "".join(ch for ch in str(raw or "") if ch >= " " or ch == "\n").strip()[:limit]


def _clean_otp(raw) -> str:
    digits = re.sub(r"[-\s]+", "", str(raw or "").strip())
    return digits if _OTP_STRICT_RE.fullmatch(digits) else ""


def handle_phone_notification(payload: dict) -> dict:
    raw_key = str(payload.get("key") or "").strip().replace("\x00", "")
    key = _SAFE_KEY_RE.sub("_", raw_key)[:96] or secrets.token_hex(6)
    pkg = _clean_text(payload.get("package"), 120)
    app_name = _clean_text(payload.get("app_name") or pkg or "Smartphone", 60) or "Smartphone"
    title = _clean_text(payload.get("title"), 160)
    text = _clean_text(payload.get("text"), 600)
    can_reply = bool(payload.get("can_reply", False))
    reply_title = _clean_text(payload.get("reply_title") or "Reply", 40) or "Reply"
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

    sig = f"{pkg}|{title}|{text}"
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
                str(prev_item.get("package") or "") == pkg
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
        items = [x for x in existing if x.get("key") != key]
        items.insert(0, entry)
        qc.write_json(_notifs_path(), items[:20])

    def _show_interactive() -> None:
        if not shutil.which("notify-send"):
            return
        header = f"{app_name}: {title}" if title and title.lower() != app_name.lower() else (title or app_name)
        body = text or title
        if otp:
            body = f"{body}\n2FA Code: {otp}"

        cmd = [
            "notify-send", "-a", "HyprLink", "-i", "phone", "--wait",
            "-h", f"string:x-hyprlink-key:{key}",
            "--action=default=Open on PC",
        ]
        if can_reply:
            clean_reply = reply_title.lstrip("↩↪ ").strip() or "Reply"
            cmd += [
                "-h", f"string:x-hyprlink-reply-key:{key}",
                "-h", f"string:x-hyprlink-reply-app:{app_name}",
                f"--action=reply={clean_reply}",
            ]
        for act in actions:
            cmd += [f"--action=act_{act['index']}={act['title']}"]
        if otp:
            cmd += [f"--action=copy=Copy code {otp}"]
        cmd += ["--action=dismiss=Dismiss on phone"]
        cmd += ["--", header[:120], body[:460]]
        proc: subprocess.Popen | None = None
        try:
            with _NOTIF_LOCK:
                old = _NOTIF_PROCS.pop(key, None)
                evicted: list[subprocess.Popen] = []
                while len(_NOTIF_PROCS) >= 12:
                    oldest_key = next(iter(_NOTIF_PROCS))
                    evicted.append(_NOTIF_PROCS.pop(oldest_key))
            for stale_proc in ([old] if old is not None else []) + evicted:
                if stale_proc.poll() is None:
                    try:
                        stale_proc.terminate()
                    except OSError:
                        pass
            proc = subprocess.Popen(
                cmd, env=qc.wayland_env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            with _NOTIF_LOCK:
                _NOTIF_PROCS[key] = proc
            stdout, _ = proc.communicate(timeout=90)
            chosen = (stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            return
        finally:
            with _NOTIF_LOCK:
                if proc is not None and _NOTIF_PROCS.get(key) is proc:
                    _NOTIF_PROCS.pop(key, None)

        if chosen in ("default", "open"):
            opened_exact = queue_phone_open(key, pkg)
            launch_scrcpy(pkg, app_name, open_via_phone=opened_exact)
        elif chosen == "copy" and otp:
            clip.write_clipboard(otp, record_history=False)
            qc.notify("2FA code copied", "Verification code copied to clipboard.")
        elif chosen == "reply" and can_reply:
            reply_text = _prompt_reply_text(app_name, header)
            if reply_text:
                queue_phone_reply(key, reply_text)
                qc.notify("Reply sent", f"To {app_name}: {reply_text[:120]}")
        elif chosen.startswith("act_"):
            try:
                idx = int(chosen[4:])
            except ValueError:
                return
            label = next((a["title"] for a in actions if a["index"] == idx), "Action")
            queue_phone_action(key, idx)
            qc.notify(app_name, f"Triggered: {label}")
        elif chosen == "dismiss":
            queue_phone_dismiss(key)

    if not config.phone_notifications_enabled():
        return {"ok": True, "muted": True, "otp": otp}

    def _bounded_interactive() -> None:
        if not _NOTIF_SEM.acquire(blocking=False):
            return
        try:
            _show_interactive()
        finally:
            _NOTIF_SEM.release()

    threading.Thread(target=_bounded_interactive, daemon=True).start()
    return {"ok": True, "otp": otp}
