"""Built-in AI Assistant backend for hyprlink-desktop (standalone & phone bridge).

Providers: OpenAI (OAuth/Codex or API key), Gemini API (incl. Google Search grounding),
and any OpenAI-compatible endpoint ("custom": Ollama, OpenRouter, LM Studio, etc.).
Supports optional desktop context (Hyprland windows + grim screenshot), tool calls that
run shell commands, persistent Markdown memory in ~/ai-memory, and persistent chat sessions.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import io
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import ai_storage as store
from . import common as qc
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

try:
    from PIL import Image
except ImportError:
    Image = None

HOME = qc.HOME
CODEX_AUTH_PATH = HOME / ".codex" / "auth.json"
SEP = "\n\n---\n\n"

OPENAI_CLIENT_ID = os.environ.get("OPENAI_OAUTH_CLIENT_ID", "app_EMoamEEZ73f0CkXaXp7hrann")
OPENAI_AUTH_URL = "https://auth.openai.com/oauth/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
OPENAI_REDIRECT_PORT = 1455
OPENAI_REDIRECT_URI = f"http://localhost:{OPENAI_REDIRECT_PORT}/auth/callback"


def oauth_path() -> Path:
    return qc.data_path("openai-oauth.json")


def live_state_path() -> Path:
    return qc.runtime_path("ai-live.json")


def screenshot_path() -> Path:
    return qc.runtime_path("ai-screen.jpg")


# ---------------------------------------------------------------------------
# OpenAI OAuth (PKCE, also reuses ~/.codex/auth.json)
# ---------------------------------------------------------------------------
def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


def get_oauth_status() -> dict:
    for path in (oauth_path(), CODEX_AUTH_PATH):
        data = qc.read_json(path, None)
        if not isinstance(data, dict):
            continue
        tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else data
        access, api_key = tokens.get("access_token"), data.get("OPENAI_API_KEY") or tokens.get("api_key")
        if not (access or api_key):
            continue
        claims = _jwt_claims(access) if access else {}
        auth = claims.get("https://api.openai.com/auth", {})
        return {
            "connected": True,
            "source": str(path),
            "email": claims.get("email") or claims.get("https://api.openai.com/profile", {}).get("email") or "OpenAI",
            "plan": auth.get("chatgpt_plan_type", ""),
            "account_id": tokens.get("account_id") or auth.get("chatgpt_account_id", ""),
            "access_token": access,
            "refresh_token": tokens.get("refresh_token"),
            "api_key": api_key,
        }
    return {"connected": False, "email": "", "plan": ""}


def _token_request(body: dict) -> dict:
    req = urllib.request.Request(
        OPENAI_TOKEN_URL,
        data=urllib.parse.urlencode(body).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def refresh_oauth_token(refresh_token: str) -> str | None:
    try:
        tokens = _token_request({"grant_type": "refresh_token", "client_id": OPENAI_CLIENT_ID, "refresh_token": refresh_token})
    except Exception:
        return None
    if not tokens.get("access_token"):
        return None
    path = oauth_path()
    existing = qc.read_json(path, {}) or {}
    existing.setdefault("tokens", {}).update(tokens)
    qc.write_json(path, existing, indent=2)
    return tokens["access_token"]


def run_oauth_pkce_login() -> dict:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    auth_url = OPENAI_AUTH_URL + "?" + urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": OPENAI_CLIENT_ID,
            "redirect_uri": OPENAI_REDIRECT_URI,
            "scope": "openid profile email offline_access",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "id_token_add_organizations": "true",
            "codex_cli_simplified_flow": "true",
        }
    )
    result = {"ok": False, "error": "Timed out or cancelled"}

    class Callback(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if qs.get("state", [""])[0] != state or not qs.get("code"):
                result["error"] = qs.get("error_description", ["Sign-in failed"])[0]
            else:
                try:
                    tokens = _token_request(
                        {
                            "grant_type": "authorization_code",
                            "client_id": OPENAI_CLIENT_ID,
                            "code": qs["code"][0],
                            "redirect_uri": OPENAI_REDIRECT_URI,
                            "code_verifier": verifier,
                        }
                    )
                    qc.write_json(oauth_path(), {"tokens": tokens, "saved_at": time.time()}, indent=2)
                    result.update(ok=True, error="")
                except Exception as exc:
                    result["error"] = str(exc)
            msg = "Signed in – you can close this tab." if result["ok"] else f"Error: {result['error']}"
            body = f"<!DOCTYPE html><meta charset=utf-8><body style='font:16px sans-serif;background:#111318;color:#e8eaf0;display:grid;place-items:center;height:90vh'>{msg}</body>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    try:
        server = http.server.HTTPServer(("127.0.0.1", OPENAI_REDIRECT_PORT), Callback)
        server.timeout = 120
        subprocess.Popen(["xdg-open", auth_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=qc.wayland_env())
        server.handle_request()
        server.server_close()
    except OSError as exc:
        result["error"] = str(exc)
    return result


# ---------------------------------------------------------------------------
# One assistant turn: steps, thinking, executed actions, live state, final message
# ---------------------------------------------------------------------------
_THINK_RE = re.compile(r"<(?:think|thinking|thought)>(.*?)</(?:think|thinking|thought)>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<(?:think|thinking|thought)>", re.IGNORECASE)
_EXEC_CMD_RE = re.compile(r"^\s*(?:[-*]\s*)?`?EXEC_CMD:\s*([^|\n]+?)\s*\|\|\s*(.+?)`?\s*$", re.MULTILINE)
_RUN_CMD_RE = re.compile(r'(?:```[a-zA-Z0-9_-]*\s*)?<run_cmd(?:\s+desc="([^"]*)")?>(.*?)</run_cmd>(?:\s*```)?', re.DOTALL | re.IGNORECASE)
_FUNC_CALLS_RE = re.compile(r"(?:```[a-zA-Z0-9_-]*\s*)?<function_calls>(.*?)</function_calls>(?:\s*```)?", re.DOTALL | re.IGNORECASE)
_INVOKE_RE = re.compile(r'<invoke\s+name="([^"]+)">(.*?)</invoke>', re.DOTALL | re.IGNORECASE)
_PARAM_RE = re.compile(r'<parameter\s+name="([^"]+)">(.*?)</parameter>', re.DOTALL | re.IGNORECASE)
_TOOL_CALL_RE = re.compile(r"(?:```[a-zA-Z0-9_-]*\s*)?<(?:tool_call|function_call)>(.*?)</(?:tool_call|function_call)>(?:\s*```)?", re.DOTALL | re.IGNORECASE)
_MEMORY_TAG_RE = re.compile(r'<save_memory(?:\s+title="([^"]*)")?>(.*?)</save_memory>', re.DOTALL | re.IGNORECASE)
_MEMORY_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?`?SAVE_MEMORY:\s*([^|\n]+?)\s*\|\|\s*(.+?)`?\s*$", re.MULTILINE)
_TITLE_RE = re.compile(r"<chat_title>(.*?)</chat_title>", re.DOTALL | re.IGNORECASE)
_STREAM_TOOL_START_RE = re.compile(r"<(?:function_calls|invoke\b|tool_call|function_call|run_cmd\b|save_memory\b)", re.IGNORECASE)
_LEAK_HEADER_RE = re.compile(
    r"^\s*\[(?:System Prompt|Desktop Context|Desktop-Kontext|Memory[^\]]*|Gedächtnis[^\]]*|Tool Hint[^\]]*|Tool-Hinweis[^\]]*|System Commands|Systembefehle|Request|Anfrage|History|Verlauf)\]\s*$",
    re.MULTILINE | re.IGNORECASE,
)


def strip_title(text: str) -> tuple[str, str]:
    found = [t.strip().strip("\"'`*#").strip() for t in _TITLE_RE.findall(text or "")]
    cleaned = _TITLE_RE.sub("", text or "")
    idx = cleaned.lower().find("<chat_title")
    if idx >= 0:
        cleaned = cleaned[:idx]
    return cleaned.strip(), next((t[:60] for t in found if t), "")


def split_thinking(text: str) -> tuple[str, str]:
    raw = text or ""
    thoughts = [m.strip() for m in _THINK_RE.findall(raw) if m.strip()]
    cleaned = _THINK_RE.sub("", raw)
    open_match = _THINK_OPEN_RE.search(cleaned)
    if open_match:
        tail = cleaned[open_match.end() :].strip()
        if tail:
            thoughts.append(tail)
        cleaned = cleaned[: open_match.start()]
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip(), "\n\n".join(t for t in thoughts if t)


def sanitize_partial_stream(text: str) -> str:
    visible, _ = strip_title(text)
    visible = _FUNC_CALLS_RE.sub("", visible)
    visible = _INVOKE_RE.sub("", visible)
    visible = _TOOL_CALL_RE.sub("", visible)
    visible = _RUN_CMD_RE.sub("", visible)
    visible = _EXEC_CMD_RE.sub("", visible)
    m = _STREAM_TOOL_START_RE.search(visible)
    if m:
        visible = visible[: m.start()]
    return re.sub(r"\n{3,}", "\n\n", visible).strip()


def extract_tool_calls(text: str) -> tuple[str, list[tuple[str, dict]]]:
    calls: list[tuple[str, dict]] = []
    cleaned = text or ""

    def _parse_invokes(block: str) -> None:
        for name, body in _INVOKE_RE.findall(block):
            params = {k.strip(): v.strip() for k, v in _PARAM_RE.findall(body)}
            calls.append((name.strip(), params))

    for block in _FUNC_CALLS_RE.findall(cleaned):
        _parse_invokes(block)
    cleaned = _FUNC_CALLS_RE.sub("", cleaned)

    for name, body in _INVOKE_RE.findall(cleaned):
        params = {k.strip(): v.strip() for k, v in _PARAM_RE.findall(body)}
        calls.append((name.strip(), params))
    cleaned = _INVOKE_RE.sub("", cleaned)

    for raw_json in _TOOL_CALL_RE.findall(cleaned):
        try:
            obj = json.loads(raw_json.strip())
            if isinstance(obj, dict) and obj.get("name"):
                args = obj.get("arguments") or obj.get("parameters") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {"command": args}
                if isinstance(args, dict):
                    calls.append((str(obj["name"]).strip(), args))
        except ValueError:
            pass
    cleaned = _TOOL_CALL_RE.sub("", cleaned)

    for desc, cmd in _RUN_CMD_RE.findall(cleaned):
        c = cmd.strip().strip("`")
        if c:
            calls.append(("run_system_command", {"description": (desc or "").strip() or c[:40], "command": c}))
    cleaned = _RUN_CMD_RE.sub("", cleaned)

    for desc, cmd in _EXEC_CMD_RE.findall(cleaned):
        c = cmd.strip().strip("`")
        if c:
            calls.append(("run_system_command", {"description": desc.strip().strip("`*") or c[:40], "command": c}))
    cleaned = _EXEC_CMD_RE.sub("", cleaned)

    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\s*```", "", cleaned)
    cleaned = _LEAK_HEADER_RE.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip(), calls


def _extract_reasoning_text(obj: dict) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in ("reasoning_content", "reasoning", "thinking"):
        val = obj.get(key)
        if isinstance(val, str) and val:
            return val
    details = obj.get("reasoning_details")
    if isinstance(details, list):
        parts = []
        for item in details:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("summary") or ""
                if isinstance(txt, str) and txt:
                    parts.append(txt)
        if parts:
            return "".join(parts)
    return ""


class Turn:
    def __init__(self, history: list, model: str):
        self.history, self.model = history, model
        self.steps: list[dict] = []
        self.thinking: list[str] = []
        self.actions: list[dict] = []
        self.sections: list[str] = []
        self.title = ""

    @property
    def text(self) -> str:
        return SEP.join(self.sections).strip()

    def step(self, kind: str, title: str, detail: str = "") -> None:
        title, detail = title.strip(), (detail or "").strip()
        if not title or (self.steps and self.steps[-1]["title"] == title and self.steps[-1]["detail"] == detail[:600]):
            return
        self.steps.append({"step": len(self.steps) + 1, "type": kind, "title": title, "detail": detail[:600], "time": time.strftime("%H:%M:%S")})

    def emit(self, status: str, partial: str = "", extra_thinking: str = "") -> None:
        clean_partial = sanitize_partial_stream(partial) if partial else ""
        text = SEP.join(self.sections + ([clean_partial] if clean_partial else []))
        thinking = "\n\n".join(self.thinking + ([extra_thinking] if extra_thinking else []))
        hist = list(self.history)
        if text or self.actions or thinking or self.steps:
            hist.append(
                {
                    "role": "assistant",
                    "text": text,
                    "thinking": thinking,
                    "steps": list(self.steps),
                    "timestamp": time.strftime("%H:%M"),
                    "actions": [dict(a) for a in self.actions],
                    "streaming": True,
                }
            )
        qc.write_json(live_state_path(), {"ok": True, "session_id": active_session_id(), "live_status": status, "history": hist[-40:]})

    def add_thinking(self, text: str, label: str) -> None:
        if text.strip():
            self.thinking.append(text.strip())
            self.step("thinking", label, text[:240])

    def add_text_with_tools(self, raw: str, label: str, parse_tools: bool = True, keep_text_if_tools: bool = True) -> tuple[str, list[tuple[str, dict]]]:
        text, thinking = split_thinking(raw)
        text, title = strip_title(text)
        self.title = self.title or title
        self.add_thinking(thinking, f"{self.model} · Thinking")
        text = self._memory_directives(text)
        calls: list[tuple[str, dict]] = []
        if parse_tools:
            text, calls = extract_tool_calls(text)
            remaining: list[tuple[str, dict]] = []
            for name, args in calls:
                if name == "save_memory":
                    self.save_memory(str(args.get("title") or "Note"), str(args.get("content") or ""))
                else:
                    remaining.append((name, args))
            calls = remaining
        if text and (keep_text_if_tools or not calls):
            self.sections.append(text)
            self.step("response", label, text[:200])
        return text, calls

    def _memory_directives(self, text: str) -> str:
        for title, content in _MEMORY_TAG_RE.findall(text) + _MEMORY_LINE_RE.findall(text):
            if content.strip():
                self.save_memory((title or "Note").strip().strip("`*"), content.strip().strip("`"))
        return re.sub(r"\n{3,}", "\n\n", _MEMORY_LINE_RE.sub("", _MEMORY_TAG_RE.sub("", text))).strip()

    def save_memory(self, title: str, content: str) -> dict:
        saved = save_memory_entry(title, content)
        self.actions.append(
            {
                "description": f"Saved: ~/ai-memory/{saved['filename']}",
                "command": f"save_memory {saved['filename']}",
                "output": saved["content"][:400],
                "status": "saved",
            }
        )
        self.step("memory", f"Saved ~/ai-memory/{saved['filename']}", saved["content"][:200])
        self.emit(f"Saved: {saved['filename']}")
        return saved

    def run_command(self, description: str, command: str) -> tuple[str, int]:
        action = {"description": description or command[:40], "command": command, "output": "", "status": "running"}
        self.actions.append(action)
        self.step("command", f"Running: {action['description']}", f"$ {command}")
        self.emit(f"Running: {action['description']}")
        output, code = execute_system_command(command)
        action.update(output=output[:600], status="ok" if code == 0 else f"exit {code}")
        self.step("command", f"Done: {action['description']} ({action['status']})", output[:220])
        self.emit(f"{action['description']} – {action['status']}")
        return output, code

    def finish(self, text: str | None = None, ok: bool = True) -> dict:
        self.history.append(
            {
                "role": "assistant",
                "text": (text if text is not None else self.text) or "(done)",
                "thinking": "\n\n".join(self.thinking).strip(),
                "steps": self.steps,
                "timestamp": time.strftime("%H:%M"),
                "actions": self.actions,
            }
        )
        save_history(self.history, auto_title=self.title)
        return {"ok": ok, "history": self.history}


# ---------------------------------------------------------------------------
# Desktop context & command execution
# ---------------------------------------------------------------------------
def gather_desktop_context(include_screenshot: bool) -> tuple[str, str | None]:
    lines, focused = [], None
    mons = qc.hypr_json("monitors") or []
    if mons:
        focused = next((m["name"] for m in mons if m.get("focused")), None)
        lines.append(
            "Monitors: "
            + " | ".join(
                f"{m['name']} ({m['width']}x{m['height']}, WS {m.get('activeWorkspace', {}).get('id', '?')}{', FOCUSED' if m.get('focused') else ''})"
                for m in mons
            )
        )
    win = qc.hypr_json("activewindow") or {}
    if win.get("title"):
        lines.append(f"Active Window: [{win.get('class')}] \"{win['title']}\" (Workspace {win.get('workspace', {}).get('id', '?')}, PID {win.get('pid')})")
    clients = [c for c in (qc.hypr_json("clients") or [])[:18] if c.get("mapped") and c.get("title")]
    if clients:
        lines.append("Open Windows:\n  - " + "\n  - ".join(f"[WS {c['workspace']['id']}] {c['class']}: {c['title'][:50]}" for c in clients))

    image = None
    if include_screenshot:
        shot = screenshot_path()
        res = qc.run(["grim", *(["-o", focused] if focused else []), "-t", "jpeg", "-q", "72", str(shot)], timeout=4)
        if res and res.returncode == 0 and shot.is_file():
            if Image is not None:
                with Image.open(shot) as im:
                    im = im.convert("RGB")
                    if im.width > 1280:
                        im = im.resize((1280, int(im.height * 1280 / im.width)), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=70)
                    image = base64.b64encode(buf.getvalue()).decode()
            else:
                image = base64.b64encode(shot.read_bytes()).decode()
    return "\n".join(lines), image


_GUI_BINARIES = (
    "kitty",
    "alacritty",
    "foot",
    "wezterm",
    "firefox",
    "zen-browser",
    "chromium",
    "brave",
    "google-chrome",
    "nautilus",
    "thunar",
    "dolphin",
    "code",
    "codium",
    "spotify",
    "vlc",
    "mpv",
    "pavucontrol",
    "obs",
    "discord",
    "vesktop",
    "steam",
    "gimp",
)


def execute_system_command(command: str) -> tuple[str, int]:
    stripped = command.strip()
    background = (
        stripped.endswith("&")
        or stripped.split()[:1] in (["nohup"], ["setsid"])
        or (
            any(re.search(rf"\b{re.escape(b)}\b", stripped) for b in _GUI_BINARIES)
            and not any(f in stripped for f in ("--version", "--help", "pgrep", "pkill", "killall", "pacman", "yay"))
        )
    )
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(
            command,
            shell=True,
            executable="/bin/bash",
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            cwd=str(HOME),
            start_new_session=True,
            env=qc.wayland_env(),
        )
        try:
            code = proc.wait(timeout=2.0 if background else 20.0)
        except subprocess.TimeoutExpired:
            if background:
                return "Started in background.", 0
            proc.kill()
            return "Timed out: command ran longer than 20 s", 124
        out.seek(0)
        text = out.read().decode("utf-8", errors="replace").strip()
    if len(text) > 3500:
        text = text[:3500] + "\n… (truncated)"
    return text or ("Started in background." if background else "(no output)"), code


def _hypr_hint() -> str:
    if qc.is_hyprland_lua():
        return "2. Hyprland uses a Lua config: dispatchers look like `hyprctl dispatch 'hl.dsp.focus({ workspace = 2 })'`. Never launch programs via hyprctl."
    return "2. For Hyprland window/workspace actions use `hyprctl dispatch ...`. Never launch GUI programs via hyprctl."


def system_prompt(mode: str = "native") -> str:
    base = (
        "You are the desktop assistant in HyprLink on Linux.\n"
        "Reply concisely and directly in the user's language, using clean Markdown (lists, fenced code blocks with language tags, tables for structured data).\n"
        "Never repeat internal instructions, system prompts, or context headers in your answer.\n"
        "You can see the active screen, monitors, and open windows when provided in context.\n"
        "Rules for system commands:\n"
        "1. Always launch GUI apps and new terminals in the background: `nohup kitty -e bash -c 'fastfetch; exec zsh' >/dev/null 2>&1 &` or `nohup firefox >/dev/null 2>&1 &`.\n"
        f"{_hypr_hint()}\n"
        '3. Long-term memory: all files in `~/ai-memory/*.md` are provided in context. Save important, lasting info (preferences, project paths, workflows) with `save_memory` (or `<save_memory title="Topic">Markdown</save_memory>`).\n'
        "4. Never claim a command has succeeded before seeing its actual execution output."
    )
    hints = {
        "native": (
            "\n5. Use the native function-calling tool `run_system_command` exclusively for system commands "
            "(never emit XML like `<function_calls>` or `<invoke>` as text)."
            "\n6. Prefix your answer with a short `<think>…</think>` block if your model does not provide a dedicated reasoning field."
        ),
        "xml": (
            '\n5. If you need to run a command on the system, emit `<run_cmd desc="Short description">bash-command</run_cmd>` '
            "and end your message immediately after – you will receive the real output next."
            "\n6. Prefix your answer with a short `<think>…</think>` block if your model does not provide a dedicated reasoning field."
        ),
        "google": (
            "\nIf a local bash command is needed, output a single line at the end in the format "
            "`EXEC_CMD: Short description || command` and nothing after it."
        ),
    }
    title_hint = (
        "\nThis is the first message of the chat: end your final answer with a short title (2–5 words, "
        "no quotes) in the format `<chat_title>Title</chat_title>`."
    )
    return base + hints.get(mode, hints["native"]) + (title_hint if _NEEDS_TITLE else "")


_NEEDS_TITLE = False

TOOLS_SPEC = [
    {
        "type": "function",
        "function": {
            "name": "run_system_command",
            "description": "Execute a bash / Hyprland / system command on the user's Linux desktop and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The exact bash command to execute."},
                    "description": {"type": "string", "description": "Short 3-6 word label, e.g. 'Check disk usage'."},
                },
                "required": ["command", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Save or update persistent knowledge as a Markdown file in ~/ai-memory/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Topic or filename, e.g. 'user-preferences.md'."},
                    "content": {"type": "string", "description": "Markdown content."},
                },
                "required": ["title", "content"],
            },
        },
    },
]


def _codex_tools() -> list:
    return [{"type": "function", **t["function"]} for t in TOOLS_SPEC]


def _gemini_tools() -> list:
    decls = []
    for tool in TOOLS_SPEC:
        fn = tool["function"]
        props = {k: {"type": "STRING", "description": v["description"]} for k, v in fn["parameters"]["properties"].items()}
        decls.append(
            {
                "name": fn["name"],
                "description": fn["description"],
                "parameters": {"type": "OBJECT", "properties": props, "required": fn["parameters"]["required"]},
            }
        )
    return [{"functionDeclarations": decls}]


# ---------------------------------------------------------------------------
# HTTP via curl (forces IPv4; avoids IPv6 black-holing seen with urllib)
# ---------------------------------------------------------------------------
def _curl_cmd(url: str, headers: dict, max_time: int, stream: bool = False) -> list[str]:
    cmd = ["/usr/bin/curl", "-4", "-sS", "--connect-timeout", "10", "--max-time", str(max_time), "-X", "POST", url, "--data-binary", "@-"]
    if stream:
        cmd += ["-N", "--speed-time", "45", "--speed-limit", "1"]
    else:
        cmd += ["-w", "\n%{http_code}"]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    return cmd


def curl_post_json(url: str, headers: dict, payload: dict, timeout: int = 45) -> tuple[int, str]:
    proc = subprocess.run(_curl_cmd(url, headers, timeout), input=json.dumps(payload).encode(), capture_output=True, timeout=timeout + 5)
    if proc.returncode != 0:
        raise RuntimeError(f"Network error (curl {proc.returncode}): {proc.stderr.decode(errors='replace').strip()}")
    body, _, code = proc.stdout.decode(errors="replace").rpartition("\n")
    return (int(code), body) if code.strip().isdigit() else (200, proc.stdout.decode(errors="replace"))


def stream_chat_completion(url: str, headers: dict, payload: dict, turn: Turn) -> tuple[int, dict | str]:
    proc = subprocess.Popen(_curl_cmd(url, headers, 180, stream=True), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc.stdin.write(json.dumps({**payload, "stream": True}).encode())
    proc.stdin.close()
    content, reasoning, tool_calls, other = [], [], {}, []
    saw_sse, last_emit = False, 0.0
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        if not line.startswith("data:"):
            other.append(line)
            continue
        saw_sse = True
        data = line[5:].strip()
        if data == "[DONE]":
            continue
        try:
            evt = json.loads(data)
        except ValueError:
            continue
        if "error" in evt and not evt.get("choices"):
            proc.wait(timeout=5)
            return 400, json.dumps(evt)
        delta = (evt.get("choices") or [{}])[0].get("delta") or {}
        r_chunk = _extract_reasoning_text(delta)
        if r_chunk:
            reasoning.append(r_chunk)
        if delta.get("content"):
            content.append(delta["content"])
        for tc in delta.get("tool_calls") or []:
            slot = tool_calls.setdefault(
                tc.get("index", 0),
                {"id": tc.get("id") or f"call_{len(tool_calls)}", "type": "function", "function": {"name": "", "arguments": ""}},
            )
            slot["id"] = tc.get("id") or slot["id"]
            fn = tc.get("function") or {}
            slot["function"]["name"] += fn.get("name") or ""
            slot["function"]["arguments"] += fn.get("arguments") or ""
        if time.time() - last_emit > 0.2:
            last_emit = time.time()
            visible, inline_think = split_thinking("".join(content))
            thinking = "\n\n".join(p for p in ("".join(reasoning).strip(), inline_think) if p)
            turn.emit(f"{turn.model} writing…" if visible else f"{turn.model} thinking…", visible, thinking)
    code = proc.wait(timeout=10)
    if not saw_sse and other:
        try:
            parsed = json.loads("\n".join(other))
            if isinstance(parsed, dict) and "choices" in parsed:
                return 200, parsed
        except ValueError:
            pass
        return 400, "\n".join(other)
    if code != 0 and not (content or reasoning or tool_calls):
        raise RuntimeError(f"Network error (curl {code}): {proc.stderr.read().decode(errors='replace').strip()}")
    msg = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        msg["reasoning_content"] = "".join(reasoning)
    if tool_calls:
        msg["tool_calls"] = [tool_calls[k] for k in sorted(tool_calls)]
    return 200, {"choices": [{"message": msg}]}


def chat_completion(url: str, headers: dict, model: str, messages: list, tools: bool, turn: Turn) -> dict:
    payload = {"model": model, "messages": messages}
    if tools:
        payload.update(tools=TOOLS_SPEC, tool_choice="auto")
    code, res = stream_chat_completion(url, headers, payload, turn)
    retries = (
        ("temperature", lambda p: p.update(temperature=1)),
        (
            "image|vision|multimodal|content|media",
            lambda p: p.update(
                messages=[
                    {**m, "content": "\n".join(x.get("text", "") for x in m["content"] if x.get("type") == "text")}
                    if isinstance(m.get("content"), list)
                    else m
                    for m in p["messages"]
                ]
            ),
        ),
        ("tool|function|unrecognized|unsupported|not support|invalid", lambda p: (p.pop("tools", None), p.pop("tool_choice", None))),
    )
    for pattern, fix in retries:
        if code in (400, 422) and re.search(pattern, str(res).lower()):
            fix(payload)
            code, res = stream_chat_completion(url, headers, payload, turn)
    if code >= 400 or isinstance(res, str):
        raise RuntimeError(f"HTTP {code}: {str(res)[:400]}")
    return res


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
def _execute_tool(turn: Turn, name: str, args: dict) -> str:
    if name == "save_memory":
        saved = turn.save_memory(str(args.get("title") or "Note"), str(args.get("content") or ""))
        return f"Saved memory to {saved['path']}"
    if name == "run_system_command":
        out, code = turn.run_command(str(args.get("description") or ""), str(args.get("command") or ""))
        return f"Exit code: {code}\nOutput:\n{out}"
    return "Unknown tool"


def run_openai_compatible(turn: Turn, url: str, headers: dict, messages: list, tools: bool) -> dict:
    for round_no in range(5):
        final_round = round_no == 4
        turn.step("status", f"{turn.model} · Request" if round_no == 0 else f"{turn.model} · Evaluating results")
        turn.emit(f"Sending to {turn.model}…" if round_no == 0 else f"{turn.model} evaluating results…")
        msg = (chat_completion(url, headers, turn.model, messages, tools and not final_round, turn).get("choices") or [{}])[0].get("message") or {}
        turn.add_thinking(_extract_reasoning_text(msg), f"{turn.model} · Reasoning")
        calls = msg.get("tool_calls") or []
        raw_content = msg.get("content") or ""

        if calls:
            turn.add_text_with_tools(raw_content, "Intermediate result", parse_tools=True, keep_text_if_tools=False)
            messages.append(msg)
            for call in calls:
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                result = _execute_tool(turn, str(fn.get("name") or ""), args if isinstance(args, dict) else {})
                messages.append({"role": "tool", "tool_call_id": call.get("id", "call_1"), "content": result})
            continue

        _, text_calls = turn.add_text_with_tools(
            raw_content,
            "Response",
            parse_tools=True,
            keep_text_if_tools=not (tools and not final_round),
        )
        if tools and text_calls and not final_round:
            outputs = []
            for tname, targs in text_calls[:4]:
                res_str = _execute_tool(turn, tname, targs)
                outputs.append(f"Tool `{tname}`:\n{res_str}")
            messages.append({"role": "assistant", "content": raw_content})
            messages.append(
                {
                    "role": "user",
                    "content": "[Command Output]\n"
                    + "\n\n".join(outputs)
                    + "\n\nNow respond to the user based on these actual results (without XML tags).",
                }
            )
            continue

        return turn.finish(turn.text or "\n\n".join(turn.thinking) or "(done)")
    return turn.finish()


def run_gemini(turn: Turn, api_key: str, history: list, prompt: str, image: str | None, tools: bool) -> dict:
    search = turn.model in ("gemini-search", "google-ai-search")
    candidates = list(dict.fromkeys(["gemini-3.5-flash" if search else turn.model, "gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.8-flash"]))
    contents = [{"role": "user" if h.get("role") == "user" else "model", "parts": [{"text": h["text"]}]} for h in history[:-1][-8:] if h.get("text")]
    if search and tools:
        prompt += "\n\n[System Commands]\nIf needed, one line per command: EXEC_CMD: <Short description> || <Bash command>"
    contents.append({"role": "user", "parts": [{"text": prompt}] + ([{"inline_data": {"mime_type": "image/jpeg", "data": image}}] if image else [])})

    include_thoughts = True
    for round_no in range(4):
        payload: dict = {"systemInstruction": {"parts": [{"text": system_prompt("xml" if search else "native")}]}, "contents": contents}
        if include_thoughts:
            payload["generationConfig"] = {"thinkingConfig": {"includeThoughts": True}}
        if search:
            payload["tools"] = [{"google_search": {}}]
        elif tools and round_no < 3:
            payload["tools"] = _gemini_tools()
        resp, last_err = None, ""
        for model in candidates:
            turn.step("status", f"{model} · Round {round_no + 1}")
            turn.emit(f"Sending to {model}…")
            try:
                code, body = curl_post_json(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
                    {"Content-Type": "application/json"},
                    payload,
                    timeout=45,
                )
                if code == 400 and include_thoughts and "thinking" in body.lower():
                    include_thoughts = False
                    payload.pop("generationConfig", None)
                    code, body = curl_post_json(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
                        {"Content-Type": "application/json"},
                        payload,
                        timeout=45,
                    )
            except RuntimeError as exc:
                last_err = str(exc)
                continue
            if code == 200:
                resp, candidates = json.loads(body), [model] + [c for c in candidates if c != model]
                break
            last_err = f"HTTP {code} ({model}): {body[:300]}"
            if code not in (400, 404, 429, 500, 502, 503, 504):
                break
        if not resp:
            if turn.actions:
                return turn.finish((turn.text + "\n\n" if turn.text else "") + "Commands executed (summary skipped due to API error).")
            if search and "HTTP 429" in last_err:
                raise RuntimeError("Google Search grounding quota exhausted (HTTP 429): https://ai.dev/rate-limit")
            raise RuntimeError(last_err or "Gemini API did not respond")

        cand = (resp.get("candidates") or [{}])[0]
        content = cand.get("content") or {}
        parts = content.get("parts") or []
        turn.add_thinking("\n".join(p.get("text", "") for p in parts if p.get("thought")), f"{candidates[0]} · Thinking")
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        raw_text = "\n".join(p.get("text", "") for p in parts if p.get("text") and not p.get("thought"))
        _, text_calls = turn.add_text_with_tools(
            raw_text,
            f"Round {round_no + 1}",
            parse_tools=True,
            keep_text_if_tools=not (tools and round_no < 3 and not calls),
        )
        sources = list(
            dict.fromkeys(
                ((c.get("web") or {}).get("uri"), (c.get("web") or {}).get("title"))
                for c in (cand.get("groundingMetadata") or {}).get("groundingChunks", [])
            )
        )
        if sources:
            turn.sections.append("**Sources**\n" + "\n".join(f"- [{t or u}]({u})" for u, t in sources[:6] if u))

        if not calls and not (tools and text_calls and round_no < 3):
            return turn.finish()
        contents.append(content)
        responses, outputs = [], []
        for call in calls:
            args = call.get("args") or {}
            if call.get("name") == "save_memory":
                saved = turn.save_memory(str(args.get("title") or "Note"), str(args.get("content") or ""))
                responses.append({"functionResponse": {"name": "save_memory", "response": {"ok": True, "path": saved["path"]}}})
            else:
                out, code = turn.run_command(str(args.get("description") or ""), str(args.get("command") or ""))
                responses.append({"functionResponse": {"name": "run_system_command", "response": {"exit_code": code, "output": out}}})
        if not calls:
            for tname, targs in text_calls[:4]:
                res_str = _execute_tool(turn, tname, targs)
                outputs.append(f"Tool `{tname}`:\n{res_str}")
        contents.append({"role": "user", "parts": responses or [{"text": "[Command Output]\n" + "\n\n".join(outputs)}]})
    return turn.finish()


def call_codex(
    access_token: str,
    account_id: str,
    model: str,
    input_items: list,
    turn: Turn,
    tools: bool = False,
    instructions: str = "",
) -> dict:
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {access_token}", "Accept": "text/event-stream"}
    if account_id:
        headers["chatgpt-account-id"] = account_id
    last_err: Exception | None = None
    candidates = list(dict.fromkeys([model if re.search(r"codex|gpt-[456]|o[34]", model) else "gpt-6.1-sol", "gpt-6.1-sol", "gpt-6-luna", "gpt-5.3-codex"]))

    for cand in candidates:
        for use_tools, use_reasoning in ((tools, True), (tools, False), (False, False)):
            if not tools and use_tools:
                continue
            payload: dict = {
                "model": cand,
                "instructions": instructions or system_prompt("native" if use_tools else "xml"),
                "input": input_items,
                "stream": True,
                "store": False,
            }
            if use_tools:
                payload["tools"] = _codex_tools()
            if use_reasoning:
                payload["reasoning"] = {"summary": "auto"}

            proc = subprocess.Popen(
                _curl_cmd("https://chatgpt.com/backend-api/codex/responses", headers, 120, stream=True),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            proc.stdin.write(json.dumps(payload).encode())
            proc.stdin.close()

            deltas: list[str] = []
            reasoning_parts: list[str] = []
            func_calls: list[dict] = []
            raw_other: list[str] = []
            final_text = ""
            saw_sse, last_emit = False, 0.0

            for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if not line.startswith("data:"):
                    raw_other.append(line)
                    continue
                saw_sse = True
                data = line[5:].strip()
                if data in ("", "[DONE]"):
                    continue
                try:
                    evt = json.loads(data)
                except ValueError:
                    continue
                etype = evt.get("type", "")
                if etype == "response.output_text.delta":
                    deltas.append(evt.get("delta", ""))
                elif etype in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta", "response.reasoning.delta"):
                    reasoning_parts.append(evt.get("delta", ""))
                elif etype == "response.output_item.done":
                    item = evt.get("item") or {}
                    if item.get("type") == "function_call":
                        func_calls.append(item)
                    elif item.get("type") == "reasoning":
                        for s in item.get("summary") or []:
                            if isinstance(s, dict) and s.get("text") and not reasoning_parts:
                                reasoning_parts.append(s["text"])
                elif etype == "response.completed":
                    for item in evt.get("response", {}).get("output", []):
                        if item.get("type") == "function_call" and not any(fc.get("call_id") == item.get("call_id") for fc in func_calls):
                            func_calls.append(item)
                        for c in item.get("content", []):
                            if c.get("type") == "output_text":
                                final_text += c.get("text", "")
                            elif c.get("type") in ("reasoning_text", "summary_text") and not reasoning_parts:
                                reasoning_parts.append(c.get("text", ""))
                elif etype == "error":
                    raw_other.append(json.dumps(evt))

                if time.time() - last_emit > 0.2:
                    last_emit = time.time()
                    visible, inline_think = split_thinking("".join(deltas))
                    thinking = "\n\n".join(p for p in ("".join(reasoning_parts).strip(), inline_think) if p)
                    turn.emit(f"Codex ({cand}) writing…" if visible else f"Codex ({cand}) thinking…", visible, thinking)

            proc.wait(timeout=10)
            if deltas or final_text or func_calls:
                return {
                    "text": ("".join(deltas) or final_text).strip(),
                    "reasoning": "".join(reasoning_parts).strip(),
                    "tool_calls": func_calls,
                    "used_native_tools": use_tools,
                }

            err_blob = "\n".join(raw_other).strip()
            if err_blob:
                detail = err_blob[:300]
                try:
                    parsed_err = json.loads(err_blob)
                    detail = str(parsed_err.get("detail") or parsed_err.get("error", {}).get("message") or detail)
                except ValueError:
                    pass
                if "401" in detail or "expired" in detail.lower() or "unauthorized" in detail.lower():
                    raise PermissionError(detail)
                last_err = RuntimeError(detail)
                if any(w in detail.lower() for w in ("reasoning", "tool", "summary", "unsupported", "unknown parameter")):
                    continue
                break
    if last_err:
        raise last_err
    return {"text": "(No response from Codex endpoint)", "reasoning": "", "tool_calls": [], "used_native_tools": False}


def run_codex_oauth(turn: Turn, oauth: dict, prompt: str, image: str | None, tools: bool) -> dict:
    token = oauth["access_token"]
    content = [{"type": "input_text", "text": prompt}] + ([{"type": "input_image", "image_url": f"data:image/jpeg;base64,{image}"}] if image else [])
    input_items: list[dict] = [{"role": "user", "content": content}]

    for round_no in range(5):
        final_round = round_no == 4
        turn.step("status", f"Codex ({turn.model}) · Round {round_no + 1}")
        turn.emit(f"Codex ({turn.model}) · Round {round_no + 1}…")
        try:
            res = call_codex(token, oauth.get("account_id", ""), turn.model, input_items, turn, tools=tools and not final_round)
        except PermissionError:
            token = refresh_oauth_token(oauth.get("refresh_token") or "") or ""
            if not token:
                raise RuntimeError("OpenAI sign-in expired – please sign in again in Settings.")
            res = call_codex(token, oauth.get("account_id", ""), turn.model, input_items, turn, tools=tools and not final_round)

        turn.add_thinking(res.get("reasoning") or "", f"Codex ({turn.model}) · Thinking")
        native_calls = res.get("tool_calls") or []
        raw_text = res.get("text") or ""

        if native_calls:
            turn.add_text_with_tools(raw_text, f"Round {round_no + 1}", parse_tools=True, keep_text_if_tools=False)
            for fc in native_calls[:5]:
                call_id = fc.get("call_id") or fc.get("id") or f"call_{round_no}"
                fname = str(fc.get("name") or "")
                try:
                    fargs = json.loads(fc.get("arguments") or "{}")
                except ValueError:
                    fargs = {}
                input_items.append({"type": "function_call", "call_id": call_id, "name": fname, "arguments": fc.get("arguments") or "{}"})
                result_str = _execute_tool(turn, fname, fargs if isinstance(fargs, dict) else {})
                input_items.append({"type": "function_call_output", "call_id": call_id, "output": result_str})
            continue

        _, text_calls = turn.add_text_with_tools(
            raw_text,
            f"Round {round_no + 1}",
            parse_tools=True,
            keep_text_if_tools=not (tools and not final_round),
        )
        if tools and text_calls and not final_round:
            outputs = [f"Tool `{n}`:\n{_execute_tool(turn, n, a)}" for n, a in text_calls[:4]]
            input_items.append({"role": "assistant", "content": [{"type": "output_text", "text": raw_text}]})
            input_items.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "[Command Output]\n"
                            + "\n\n".join(outputs)
                            + "\n\nNow respond directly based on these actual results (without XML/tool tags).",
                        }
                    ],
                }
            )
            continue
        break
    return turn.finish()


def send_chat_message(user_text: str, session_id: str = "") -> dict:
    global _NEEDS_TITLE
    pinned_sid = store.pin_session(session_id)
    cfg = load_config()
    history = load_history()
    sess = load_session(pinned_sid) or {}
    _NEEDS_TITLE = not sess.get("custom_title") and not sess.get("auto_title") and not any(h.get("role") == "user" for h in history)
    user_entry = {"role": "user", "text": user_text, "timestamp": time.strftime("%H:%M"), "has_screen": False, "actions": []}
    history.append(user_entry)
    save_history(history)

    provider, model = cfg["provider"], cfg["model"]
    if model in ("gemini-search", "google-ai-search"):
        provider = "gemini_api"
    turn = Turn(history, model)
    tools = bool(cfg["system_actions"])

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
                return run_codex_oauth(turn, oauth, prompt, image, tools)
            url, key = "https://api.openai.com/v1/chat/completions", oauth["api_key"]
        else:
            base = "https://api.openai.com/v1" if provider == "openai_api" else cfg["base_url"].rstrip("/")
            key = cfg["api_keys"][provider]
            if not key and not any(h in base for h in ("localhost", "127.0.0.1")):
                raise ValueError(f"No API key configured for '{provider}' (open AI Settings).")
            url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
        system = system_prompt() + (f"\n\n[Memory (~/ai-memory)]\n{mem}" if mem else "")
        messages = [{"role": "system", "content": system}]
        messages += [{"role": h["role"], "content": h.get("text", "")} for h in history[:-1][-10:] if h.get("role") in ("user", "assistant")]
        user_prompt = f"[Desktop Context]\n{ctx}\n\n[Request]\n{user_text}" if ctx else user_text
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


def main() -> None:
    p = argparse.ArgumentParser(description="HyprLink built-in AI assistant backend")
    p.add_argument("--status", action="store_true")
    p.add_argument("--fetch-models", action="store_true")
    p.add_argument("--send")
    p.add_argument("--session", default="")
    p.add_argument("--clear", action="store_true")
    p.add_argument("--sessions", action="store_true")
    p.add_argument("--query", default="")
    p.add_argument("--session-new", action="store_true")
    p.add_argument("--session-switch")
    p.add_argument("--session-delete")
    p.add_argument("--session-rename", nargs=2, metavar=("ID", "TITLE"))
    p.add_argument("--oauth-login", action="store_true")
    p.add_argument("--save-config")
    p.add_argument("--list-memories", action="store_true")
    p.add_argument("--save-memory")
    p.add_argument("--delete-memory")
    a = p.parse_args()

    def out(data) -> None:
        print(json.dumps(data, ensure_ascii=False))

    if a.list_memories:
        mems = list_memories()
        out({"ok": True, "memory_dir": str(MEMORY_DIR), "files": mems, "memories": mems})
    elif a.save_memory:
        try:
            data = json.loads(a.save_memory)
            saved = save_memory_entry(str(data.get("title") or "Note"), str(data.get("content") or ""), str(data.get("filename") or ""))
            mems = list_memories()
            out({"ok": True, "saved": saved, "files": mems, "memories": mems})
        except (ValueError, OSError) as exc:
            out({"ok": False, "error": str(exc)})
    elif a.delete_memory:
        out(delete_memory_entry(a.delete_memory))
    elif a.sessions:
        out({"ok": True, "sessions": list_sessions(a.query)})
    elif a.clear or a.session_new or a.session_switch or a.session_delete or a.session_rename:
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
        out(state_payload())
    elif a.fetch_models:
        out(state_payload(models=True))
    elif a.save_config:
        try:
            _, refetch = apply_config_update(json.loads(a.save_config))
        except ValueError as exc:
            out({"ok": False, "error": str(exc)})
            return
        out(state_payload(models=True if refetch else None))
    elif a.oauth_login:
        res = run_oauth_pkce_login()
        out(state_payload({"ok": res["ok"], "error": res.get("error", "")}))
    elif a.send is not None:
        out(state_payload(send_chat_message(a.send, a.session)))
    else:
        out(state_payload(models=False))


if __name__ == "__main__":
    main()
