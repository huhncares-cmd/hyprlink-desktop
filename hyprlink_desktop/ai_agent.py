"""Built-in AI Assistant backend facade and CLI entry point for hyprlink-desktop."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import ai_storage as store
from .ai import approval as ai_approval
from .ai.oauth import get_oauth_status, oauth_path, refresh_oauth_token, run_oauth_pkce_login
from .ai.parsing import (
    Turn,
    extract_reasoning_text,
    extract_tool_calls,
    live_state_path,
    sanitize_partial_stream,
    split_thinking,
    strip_title,
)
from .ai.providers import (
    call_codex,
    chat_completion,
    curl_post_json,
    run_codex_oauth,
    run_gemini,
    run_openai_compatible,
    stream_chat_completion,
)
from .ai.tools import (
    TOOLS_SPEC,
    execute_system_command,
    gather_desktop_context,
    screenshot_path,
    system_prompt,
)
from .ai_storage import (
    MEMORY_DIR,
    active_session_id,
    apply_config_update,
    create_session,
    delete_memory_entry,
    delete_session,
    fetch_live_models,
    list_memories,
    list_sessions,
    load_config,
    load_history,
    load_session,
    memory_context,
    rename_session,
    save_history,
    save_memory_entry,
    set_active_session,
)


def send_chat_message(user_text: str, session_id: str = "") -> dict:
    pinned_sid = store.pin_session(session_id)
    cfg = load_config()
    history = load_history()
    sess = load_session(pinned_sid) or {}
    needs_title = not sess.get("custom_title") and not sess.get("auto_title") and not any(h.get("role") == "user" for h in history)
    user_entry = {"role": "user", "text": user_text, "timestamp": time.strftime("%H:%M"), "has_screen": False, "actions": []}
    history.append(user_entry)
    save_history(history)

    provider, model = cfg["provider"], cfg["model"]
    if model in ("gemini-search", "google-ai-search"):
        provider = "gemini_api"
    turn = Turn(
        history,
        model,
        needs_title=needs_title,
        allow_system_actions=bool(cfg["system_actions"]),
        allow_memory_writes=bool(cfg.get("memory_writes", False)),
    )
    tools = bool(cfg["system_actions"]) or bool(cfg.get("memory_writes", False))

    ctx, image = "", None
    if cfg["screen_context"]:
        turn.step("status", "Gathering desktop context", "Monitors, active window" + (", screenshot" if cfg["attach_screenshot"] else ""))
        turn.emit("Capturing screen…")
        ctx, image = gather_desktop_context(cfg["attach_screenshot"])
        user_entry["has_screen"] = bool(image)
        save_history(history)

    mem = memory_context()
    prompt = (f"[Memory (~/ai-memory)]\n{mem}\n\n" if mem else "") + (f"[Desktop Context]\n{ctx}\n\n[Request]\n{user_text}" if ctx else user_text)
    try:
        if provider == "gemini_api":
            if not cfg["api_keys"]["gemini_api"]:
                raise ValueError("No Gemini API key configured (open AI Settings).")
            return run_gemini(turn, cfg["api_keys"]["gemini_api"], history, prompt, image, tools)

        if provider == "openai_oauth":
            oauth = get_oauth_status()
            if not oauth.get("connected"):
                return turn.finish("Not connected to OpenAI yet. Sign in under AI Settings or select another provider with an API key.", ok=False)
            if not oauth.get("api_key"):
                return run_codex_oauth(turn, oauth, prompt, image, tools, history=history)
            url, key = "https://api.openai.com/v1/chat/completions", oauth["api_key"]
        else:
            base = "https://api.openai.com/v1" if provider == "openai_api" else cfg["base_url"].rstrip("/")
            key = cfg["api_keys"][provider]
            if not key and not store.is_local_provider_url(base):
                raise ValueError(f"No API key configured for '{provider}' (open AI Settings).")
            url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
        # Memory notes are untrusted data: keep them out of the privileged system role and send
        # them in the user turn, exactly like the Gemini and Codex providers do.
        messages = [{"role": "system", "content": system_prompt(needs_title=needs_title)}]
        messages += [{"role": h["role"], "content": h.get("text", "")} for h in history[:-1][-10:] if h.get("role") in ("user", "assistant")]
        user_prompt = prompt
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
                ]
                if image
                else user_prompt,
            }
        )
        return run_openai_compatible(turn, url, headers, messages, tools)
    except Exception as exc:
        return turn.finish(f"**Error:** {exc}", ok=False)
    finally:
        live_state_path().unlink(missing_ok=True)
        store.unpin_session()


def state_payload(extra: dict | None = None, models: bool | None = None) -> dict:
    cfg = load_config()
    oauth = get_oauth_status()
    sid = active_session_id()
    sess = load_session(sid) or {}
    payload = {
        "ok": True,
        "config": cfg,
        "oauth": {k: oauth.get(k, "") for k in ("connected", "email", "plan")},
        "models": fetch_live_models(cfg, force=models),
        "session": {"id": sid, "title": sess.get("title") or "New Chat"},
        "sessions": list_sessions(limit=50),
        "history": list(sess.get("history") or []),
        "memories": list_memories(),
    }
    payload.update(extra or {})
    return payload


def _read_payload_input() -> str:
    env_val = os.environ.pop("HYPRLINK_PAYLOAD", None)
    if env_val is not None:
        return env_val
    try:
        return sys.stdin.read()
    except OSError:
        return ""


def main() -> None:
    p = argparse.ArgumentParser(description="HyprLink built-in AI assistant backend")
    p.add_argument("--status", action="store_true")
    p.add_argument("--fetch-models", action="store_true")
    p.add_argument("--send")
    p.add_argument("--send-stdin", action="store_true")
    p.add_argument("--session", default="")
    p.add_argument("--clear", action="store_true")
    p.add_argument("--sessions", action="store_true")
    p.add_argument("--query", default="")
    p.add_argument("--sessions-stdin", action="store_true", help="--sessions with the search query read from stdin")
    p.add_argument("--session-new", action="store_true")
    p.add_argument("--session-switch")
    p.add_argument("--session-delete")
    p.add_argument("--session-rename", nargs=2, metavar=("ID", "TITLE"))
    p.add_argument("--session-rename-json")
    p.add_argument("--session-rename-stdin", action="store_true")
    p.add_argument("--oauth-login", action="store_true")
    p.add_argument("--save-config")
    p.add_argument("--save-config-stdin", action="store_true")
    p.add_argument("--list-memories", action="store_true")
    p.add_argument("--save-memory")
    p.add_argument("--save-memory-stdin", action="store_true")
    p.add_argument("--delete-memory")
    p.add_argument("--delete-memory-stdin", action="store_true", help="--delete-memory with the filename read from stdin")
    p.add_argument("--confirm", nargs=3, metavar=("ID", "SHA256", "DECISION"))
    a = p.parse_args()

    def out(data) -> None:
        print(json.dumps(data, ensure_ascii=False))

    if a.confirm:
        cid, csha, cdec = a.confirm
        out(ai_approval.submit_command_decision(cid, csha, approved=(cdec.strip().lower() in ("approve", "yes", "true", "1")), actor="cli"))
    elif a.list_memories:
        mems = list_memories()
        out({"ok": True, "memory_dir": str(MEMORY_DIR), "files": mems, "memories": mems})
    elif a.save_memory or a.save_memory_stdin:
        try:
            raw_mem = _read_payload_input() if a.save_memory_stdin else a.save_memory
            data = json.loads(raw_mem)
            saved = save_memory_entry(str(data.get("title") or "Note"), str(data.get("content") or ""), str(data.get("filename") or ""))
            mems = list_memories()
            out({"ok": True, "saved": saved, "files": mems, "memories": mems})
        except (ValueError, OSError) as exc:
            out({"ok": False, "error": str(exc)})
    elif a.delete_memory or a.delete_memory_stdin:
        name = _read_payload_input().strip() if a.delete_memory_stdin else a.delete_memory
        out(delete_memory_entry(name))
    elif a.sessions or a.sessions_stdin:
        query = _read_payload_input().strip()[:200] if a.sessions_stdin else a.query
        out({"ok": True, "sessions": list_sessions(query)})
    elif a.clear or a.session_new or a.session_switch or a.session_delete or a.session_rename or a.session_rename_json or a.session_rename_stdin:
        if a.clear:
            save_history([])
        elif a.session_new:
            cur = load_session(active_session_id())
            if not cur or cur.get("history"):
                create_session()
        elif a.session_switch and load_session(a.session_switch):
            set_active_session(a.session_switch)
        elif a.session_delete:
            delete_session(a.session_delete)
        elif a.session_rename:
            rename_session(*a.session_rename)
        elif a.session_rename_json or a.session_rename_stdin:
            try:
                raw_ren = _read_payload_input() if a.session_rename_stdin else a.session_rename_json
                rdata = json.loads(raw_ren)
                if isinstance(rdata, dict) and rdata.get("id"):
                    rename_session(str(rdata["id"]), str(rdata.get("title") or "")[:80])
            except ValueError:
                pass
        out(state_payload())
    elif a.fetch_models:
        out(state_payload(models=True))
    elif a.save_config or a.save_config_stdin:
        try:
            raw_cfg = _read_payload_input() if a.save_config_stdin else a.save_config
            _, refetch = apply_config_update(json.loads(raw_cfg))
        except ValueError as exc:
            out({"ok": False, "error": str(exc)})
            return
        out(state_payload(models=True if refetch else None))
    elif a.oauth_login:
        res = run_oauth_pkce_login()
        out(state_payload({"ok": res["ok"], "error": res.get("error", "")}))
    elif a.send is not None or a.send_stdin:
        msg_text = _read_payload_input() if a.send_stdin else a.send
        out(state_payload(send_chat_message(msg_text, a.session)))
    else:
        out(state_payload(models=False))


__all__ = [
    "TOOLS_SPEC",
    "Turn",
    "call_codex",
    "chat_completion",
    "curl_post_json",
    "execute_system_command",
    "extract_reasoning_text",
    "extract_tool_calls",
    "gather_desktop_context",
    "get_oauth_status",
    "live_state_path",
    "main",
    "oauth_path",
    "refresh_oauth_token",
    "run_codex_oauth",
    "run_gemini",
    "run_oauth_pkce_login",
    "run_openai_compatible",
    "sanitize_partial_stream",
    "screenshot_path",
    "send_chat_message",
    "split_thinking",
    "state_payload",
    "stream_chat_completion",
    "strip_title",
    "system_prompt",
]


if __name__ == "__main__":
    main()
