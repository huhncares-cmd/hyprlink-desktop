"""Optional built-in AI assistant routes (chat, SSE stream, sessions, models, memory, command confirm)."""

from __future__ import annotations

import json
import ssl
import threading
import time

from .. import config
from .. import desktop as desk
from .. import i18n
from ..i18n import tr
from .. import policy as pol
from ..ai import approval as ai_approval
from ..ai_storage import is_valid_session_id
from . import (
    CHAT_LOCK,
    REMOTE_CONFIG_KEYS,
    Request,
    chat_busy,
    public_ai_state,
    route,
    run_agent,
    set_chat_busy,
)


@route("POST", "/api/v1/chat", access="module", module="ai", capability="ai.chat")
def chat(r: Request):
    prompt = str(r.b("prompt") or r.b("message") or "").strip()
    if not prompt:
        return 400, {"ok": False, "error": "Field 'prompt' is required."}
    # Only allow safe provider/model selection from remote devices (security flags are desktop-only)
    overrides = {k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body}
    if overrides:
        run_agent(["--save-config-stdin"], stdin_data=json.dumps(overrides))
    session_id = str(r.b("session_id") or "")
    if session_id and not is_valid_session_id(session_id):
        return 400, {"ok": False, "error": "Invalid session id."}
    args = ["--send-stdin"] + ([f"--session={session_id}"] if session_id else [])
    notify_kde = bool(r.b("kde_notify", False)) and pol.feature_allowed(r.auth, "quick_actions")

    lang = i18n.language()  # work() may run in a thread that does not know the request

    def work() -> dict:
        with CHAT_LOCK:
            set_chat_busy(True)
            try:
                res = run_agent(args, timeout=240, stdin_data=prompt, lang=lang)
            finally:
                set_chat_busy(False)
        if notify_kde and res.get("history"):
            desk.kde_push(str(r.b("kde_device") or ""), text=res["history"][-1].get("text", "")[:1500])
        return res

    if r.b("async", False):
        if chat_busy():
            return 409, {"ok": False, "error": tr("The assistant is still responding")}
        threading.Thread(target=work, daemon=True).start()
        return 202, {"ok": True, "accepted": True}
    res = public_ai_state(work())
    return {"ok": res.get("ok", True), "reply": (res.get("history") or [{}])[-1], "history": res.get("history", [])}


@route("POST", "/api/v1/ai/confirm", access="module", module="ai", capability="ai.confirm")
def ai_confirm(r: Request):
    """Explicitly approves or rejects a pending AI shell command bound to its exact SHA-256 hash."""
    approval_id = str(r.b("id") or r.b("approval_id") or "").strip()
    cmd_hash = str(r.b("sha256") or r.b("command_sha256") or "").strip()
    approved = ai_approval.parse_strict_bool(r.body.get("approved"))
    if approved is None:
        return 400, {"ok": False, "error": "Field 'approved' must be a JSON boolean (true or false)."}
    res = ai_approval.submit_command_decision(approval_id, cmd_hash, approved=approved, actor=f"device:{r.auth.device_id}")
    return (200 if res.get("ok") else 400), res


@route("GET", "/api/v1/stream", access="module", module="ai", capability="ai.stream")
def stream(r: Request):
    h = r.h
    h.close_connection = True
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Connection", "close")
    h.end_headers()
    last = ""
    for _ in range(240):
        if not pol.is_stream_authorized(r.auth, r.policy):
            break
        try:
            raw = (config.runtime_dir() / "ai-live.json").read_text(encoding="utf-8")
        except OSError:
            raw = ""
        msg = None
        if raw and raw != last:
            try:
                live_data = json.loads(raw)
            except ValueError:
                live_data = None
            if isinstance(live_data, dict):
                last, msg = raw, {"type": "live", **live_data}
        elif not raw:
            msg = {"type": "idle", "busy": chat_busy()}
        if msg:
            try:
                h.wfile.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode())
                h.wfile.flush()
            except (OSError, ssl.SSLError):
                break
        time.sleep(0.5)


@route("POST", "/api/v1/clear", access="module", module="ai", capability="ai.clear")
def clear_chat(r: Request):
    return public_ai_state(run_agent(["--clear"]))


@route("GET", "/api/v1/sessions", access="module", module="ai", capability="ai.sessions.read")
def sessions(r: Request):
    # The search query may contain private text: pass it via stdin, never via argv (/proc/<pid>/cmdline).
    return run_agent(["--sessions-stdin"], timeout=15, stdin_data=r.q("q")[:200])


@route("POST", "/api/v1/sessions", access="module", module="ai", capability="ai.sessions.write")
def session_action(r: Request):
    sid = str(r.b("id") or "")
    act = str(r.b("action") or "")
    if sid and not is_valid_session_id(sid):
        return 400, {"ok": False, "error": "Invalid session id."}
    if act == "rename" and sid:
        rename_payload = json.dumps({"id": sid, "title": str(r.b("title") or "")[:80]})
        return public_ai_state(run_agent(["--session-rename-stdin"], timeout=20, stdin_data=rename_payload))
    args = {
        "new": ["--session-new"],
        "switch": [f"--session-switch={sid}"],
        "delete": [f"--session-delete={sid}"],
    }.get(act)
    if not args or (args[0] != "--session-new" and not sid):
        return 400, {"ok": False, "error": "Unknown session action"}
    return public_ai_state(run_agent(args, timeout=20))


@route("POST", "/api/v1/config", access="module", module="ai", capability="ai.config")
def ai_config(r: Request):
    safe_patch = {k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body}
    if not safe_patch:
        return 403, {
            "ok": False,
            "error": tr("You can only change this in HyprLink on the PC"),
        }
    return public_ai_state(run_agent(["--save-config-stdin"], stdin_data=json.dumps(safe_patch)))


@route("POST", "/api/v1/models/fetch", access="module", module="ai", capability="ai.models")
def models_fetch(r: Request):
    return public_ai_state(run_agent(["--fetch-models"], timeout=45))


@route("GET", "/api/v1/memory", access="module", module="ai", capability="ai.memory.read")
def memory_list(r: Request):
    return run_agent(["--list-memories"], timeout=10)


# Manual memory edits from a paired device are explicit user actions and are intentionally NOT
# governed by the AI `memory_writes` flag (which only controls the model's own save_memory tool).
# Because notes are injected into every AI prompt, they always require an unlocked Vault, even
# when the AI module itself is configured without Vault.
@route("POST", "/api/v1/memory", access="vault_always", module="ai", capability="ai.memory.write")
def memory_save(r: Request):
    payload = json.dumps({"title": r.b("title"), "content": r.b("content")})
    res = run_agent(["--save-memory-stdin"], timeout=10, stdin_data=payload)
    return (200 if res.get("ok") else 400), res


@route("POST", "/api/v1/memory/delete", access="vault_always", module="ai", capability="ai.memory.delete")
def memory_delete(r: Request):
    return run_agent(["--delete-memory-stdin"], timeout=10, stdin_data=str(r.b("filename") or "")[:255])
