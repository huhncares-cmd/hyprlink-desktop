"""Optional built-in AI assistant routes (chat, SSE stream, sessions, models, memory)."""

from __future__ import annotations

import json
import threading
import time

from .. import config
from .. import desktop as desk
from . import (
    CHAT_LOCK,
    REMOTE_CONFIG_KEYS,
    Request,
    ai_disabled_response,
    chat_busy,
    public_ai_state,
    route,
    run_agent,
    set_chat_busy,
)


@route("POST", "/api/v1/chat", vault=True)
def chat(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    prompt = str(r.b("prompt") or r.b("message") or "").strip()
    if not prompt:
        return 400, {"ok": False, "error": "Field 'prompt' is required."}
    overrides = {k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body}
    if overrides:
        run_agent(["--save-config", json.dumps(overrides)])
    args = ["--send", prompt] + (["--session", str(r.b("session_id"))] if r.b("session_id") else [])
    notify_kde = bool(r.b("kde_notify", False))

    def work() -> dict:
        with CHAT_LOCK:
            set_chat_busy(True)
            try:
                res = run_agent(args, timeout=240)
            finally:
                set_chat_busy(False)
        if notify_kde and res.get("history"):
            desk.kde_push(str(r.b("kde_device") or ""), text=res["history"][-1].get("text", "")[:1500])
        return res

    if r.b("async", False):
        if chat_busy():
            return 409, {"ok": False, "error": "Assistant is busy with another request."}
        threading.Thread(target=work, daemon=True).start()
        return 202, {"ok": True, "accepted": True}
    res = public_ai_state(work())
    return {"ok": res.get("ok", True), "reply": (res.get("history") or [{}])[-1], "history": res.get("history", [])}


@route("GET", "/api/v1/stream", vault=True)
def stream(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    h = r.h
    h.close_connection = True
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Connection", "close")
    h.end_headers()
    last = ""
    for _ in range(240):
        try:
            raw = (config.runtime_dir() / "ai-live.json").read_text(encoding="utf-8")
        except OSError:
            raw = ""
        msg = None
        if raw and raw != last:
            last, msg = raw, {"type": "live", **json.loads(raw)}
        elif not raw:
            msg = {"type": "idle", "busy": chat_busy()}
        if msg:
            h.wfile.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode())
            h.wfile.flush()
        time.sleep(0.5)


@route("POST", "/api/v1/clear", vault=True)
def clear_chat(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return public_ai_state(run_agent(["--clear"]))


@route("GET", "/api/v1/sessions", vault=True)
def sessions(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return run_agent(["--sessions", "--query", r.q("q")[:200]], timeout=15)


@route("POST", "/api/v1/sessions", vault=True)
def session_action(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    sid = str(r.b("id") or "")
    args = {
        "new": ["--session-new"],
        "switch": ["--session-switch", sid],
        "delete": ["--session-delete", sid],
        "rename": ["--session-rename", sid, str(r.b("title") or "")[:80]],
    }.get(str(r.b("action")))
    if not args or (args[0] != "--session-new" and not sid):
        return 400, {"ok": False, "error": "Unknown session action"}
    return public_ai_state(run_agent(args, timeout=20))


@route("POST", "/api/v1/config", vault=True)
def ai_config(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return public_ai_state(
        run_agent(["--save-config", json.dumps({k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body})])
    )


@route("POST", "/api/v1/models/fetch", vault=True)
def models_fetch(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return public_ai_state(run_agent(["--fetch-models"], timeout=45))


@route("GET", "/api/v1/memory", vault=True)
def memory_list(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return run_agent(["--list-memories"], timeout=10)


@route("POST", "/api/v1/memory", vault=True)
def memory_save(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    res = run_agent(["--save-memory", json.dumps({"title": r.b("title"), "content": r.b("content")})], timeout=10)
    return (200 if res.get("ok") else 400), res


@route("POST", "/api/v1/memory/delete", vault=True)
def memory_delete(r: Request):
    if not config.ai_enabled():
        return ai_disabled_response()
    return run_agent(["--delete-memory", str(r.b("filename") or "")], timeout=10)
