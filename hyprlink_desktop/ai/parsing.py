"""Streaming response parsing, thinking/tool extraction, and assistant turn state tracking."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .. import common as qc
from ..ai_storage import active_session_id, save_history, save_memory_entry
from . import approval as ai_approval
from ..i18n import tr
from .tools import execute_system_command

SEP = "\n\n---\n\n"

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


def live_state_path() -> Path:
    return qc.runtime_path("ai-live.json")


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
        tail = cleaned[open_match.end():].strip()
        if tail:
            thoughts.append(tail)
        cleaned = cleaned[:open_match.start()]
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
        visible = visible[:m.start()]
    return re.sub(r"\n{3,}", "\n\n", visible).strip()


_FENCE_RE = re.compile(r"```[^\n]*\n[\s\S]*?```", re.MULTILINE)


def _stash_code_fences(text: str) -> tuple[str, list[str]]:
    stashed: list[str] = []

    def _rep(match: re.Match) -> str:
        idx = len(stashed)
        stashed.append(match.group(0))
        return f"\x00FENCE_{idx}\x00"

    return _FENCE_RE.sub(_rep, text or ""), stashed


def _restore_code_fences(text: str, stashed: list[str]) -> str:
    for idx, block in enumerate(stashed):
        text = text.replace(f"\x00FENCE_{idx}\x00", block)
    return text


def extract_tool_calls(text: str) -> tuple[str, list[tuple[str, dict]]]:
    calls: list[tuple[str, dict]] = []
    cleaned, fences = _stash_code_fences(text or "")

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

    cleaned = _restore_code_fences(cleaned, fences)
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\s*```", "", cleaned)
    cleaned = _LEAK_HEADER_RE.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip(), calls


def extract_reasoning_text(obj: dict) -> str:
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
    def __init__(
        self,
        history: list,
        model: str,
        *,
        needs_title: bool = False,
        allow_system_actions: bool = False,
        allow_memory_writes: bool = False,
    ):
        self.history = history
        self.model = model
        self.needs_title = needs_title
        self.allow_system_actions = bool(allow_system_actions)
        self.allow_memory_writes = bool(allow_memory_writes)
        self.steps: list[dict] = []
        self.thinking: list[str] = []
        self.actions: list[dict] = []
        self.sections: list[str] = []
        self.title = ""
        self.pending_confirmation: dict | None = None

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
        qc.write_json(
            live_state_path(),
            {
                "ok": True,
                "session_id": active_session_id(),
                "live_status": status,
                "pending_confirmation": self.pending_confirmation,
                "history": hist[-40:],
            },
        )

    def add_thinking(self, text: str, label: str) -> None:
        if text.strip():
            self.thinking.append(text.strip())
            self.step("thinking", label, text[:240])

    def add_text_with_tools(self, raw: str, label: str, parse_tools: bool = True, keep_text_if_tools: bool = True) -> tuple[str, list[tuple[str, dict]]]:
        text, thinking = split_thinking(raw)
        text, title = strip_title(text)
        self.title = self.title or title
        self.add_thinking(thinking, tr("Reasoning"))
        calls: list[tuple[str, dict]] = []
        if parse_tools:
            text = self._memory_directives(text)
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
        masked, fences = _stash_code_fences(text)
        found = _MEMORY_TAG_RE.findall(masked) + _MEMORY_LINE_RE.findall(masked)
        for title, content in found:
            if content.strip():
                if self.allow_memory_writes:
                    self.save_memory((title or "Note").strip().strip("`*"), content.strip().strip("`"))
                else:
                    self._record_blocked_memory((title or "Note").strip().strip("`*"))
        stripped = _MEMORY_LINE_RE.sub("", _MEMORY_TAG_RE.sub("", masked))
        return re.sub(r"\n{3,}", "\n\n", _restore_code_fences(stripped, fences)).strip()

    def _record_blocked_memory(self, title: str) -> None:
        self.actions.append(
            {
                "description": tr("Note not saved: {title}", title=title),
                "command": f"save_memory {title}",
                "output": tr("The assistant may not save notes. Allow it with the Memory button."),
                "status": "blocked",
            }
        )
        self.step("memory", tr("Note not saved: {title}", title=title), tr("The assistant may not save notes. Allow it with the Memory button."))
        self.emit(tr("Note not saved"))

    def save_memory(self, title: str, content: str) -> dict:
        if not self.allow_memory_writes:
            self._record_blocked_memory(title or "Note")
            return {"ok": False, "blocked": True, "error": "AI memory writes are disabled."}
        from .. import ai_storage as store

        fname = store._memory_filename(title or "Note")
        target = store.MEMORY_DIR / fname
        # CRLF from Windows-edited notes would otherwise trip the CR guard of the approval overlay.
        bounded_content = ai_approval.normalize_newlines(content)[:32768]
        if target.exists() or target.is_symlink():
            cmd_desc = tr("Replace the note {name}", name=fname)
            cmd_preview = f"save_memory --overwrite {fname}\n{bounded_content}"

            def _on_pending(pend: dict | None) -> None:
                self.pending_confirmation = pend
                self.emit(tr("Waiting for your approval…") if pend else tr("Continuing…"))

            proof, outcome = ai_approval.request_command_approval(cmd_preview, cmd_desc, on_update=_on_pending)
            if proof is None or not ai_approval.consume_proof(cmd_preview, proof):
                msg = f"Overwrite of ~/ai-memory/{fname} {outcome} by user."
                self.actions.append(
                    {
                        "description": tr("Note not replaced: {name}", name=fname),
                        "command": f"save_memory {fname}",
                        "output": msg,
                        "status": "rejected" if outcome in ("rejected", "blocked_unsafe") else "timeout",
                    }
                )
                self.step("memory", tr("Note not replaced: {name}", name=fname))
                self.emit(tr("Note not replaced: {name}", name=fname))
                return {"ok": False, "blocked": True, "error": msg}

        saved = save_memory_entry(title, bounded_content)
        self.actions.append(
            {
                "description": tr("Note saved: {name}", name=saved["filename"]),
                "command": f"save_memory {saved['filename']}",
                "output": saved["content"][:400],
                "status": "saved",
            }
        )
        self.step("memory", tr("Note saved: {name}", name=saved["filename"]), saved["content"][:200])
        self.emit(tr("Note saved: {name}", name=saved["filename"]))
        return saved

    def run_command(self, description: str, command: str) -> tuple[str, int]:
        desc = description or command[:40]
        if not self.allow_system_actions:
            action = {
                "description": desc,
                "command": command,
                "output": tr("The assistant may not run commands. Allow it with the Terminal button."),
                "status": "blocked",
            }
            self.actions.append(action)
            self.step("command", tr("Blocked: {name}", name=desc))
            self.emit(tr("Blocked: {name}", name=desc))
            return "System commands are disabled on the desktop.", 126

        action = {"description": desc, "command": command, "output": "", "status": "awaiting_confirmation"}
        self.actions.append(action)
        self.step("confirm", tr("Asked for approval: {name}", name=desc), f"$ {command}")

        def _on_pending(pend: dict | None) -> None:
            self.pending_confirmation = pend
            self.emit(tr("Waiting for your approval…") if pend else tr("Continuing…"))

        proof, outcome = ai_approval.request_command_approval(command, desc, on_update=_on_pending)
        if proof is None:
            if outcome == "blocked_unsafe":
                msg = "Command blocked: contains unsafe escape, control, or Bidi characters."
                shown, status = tr("Blocked, because the command contains hidden characters"), "blocked"
            elif outcome == "rejected":
                msg = "Command rejected by user."
                shown, status = tr("You denied this command"), "rejected"
            else:
                msg = "Command confirmation timed out (not executed)."
                shown, status = tr("Not run, there was no answer in time"), "timeout"
            action.update(output=shown, status=status)
            self.step("command", tr("Not run: {name}", name=desc), shown)
            self.emit(tr("Not run: {name}", name=desc))
            return msg, 126

        action["status"] = "running"
        self.step("command", tr("Running: {name}", name=desc), f"$ {command}")
        self.emit(tr("Running: {name}", name=desc))
        output, code = execute_system_command(command, approval=proof)
        action.update(output=output[:600], status="ok" if code == 0 else f"exit {code}")
        self.step("command", tr("Done: {name}", name=desc) if code == 0 else tr("Failed with code {n}: {name}", n=code, name=desc), output[:220])
        self.emit(tr("Done: {name}", name=desc) if code == 0 else tr("Failed with code {n}: {name}", n=code, name=desc))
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
