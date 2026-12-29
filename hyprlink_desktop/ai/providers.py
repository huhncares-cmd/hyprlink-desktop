"""AI provider transports & tool loops: OpenAI-compatible Chat Completions, Gemini API, and Codex OAuth.

Uses pure Python `urllib.request` (no `curl` subprocesses, zero secrets in process argv)
and sends Gemini API keys exclusively via the `x-goog-api-key` HTTP header.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import common as qc
from ..i18n import tr
from .oauth import refresh_oauth_token
from .parsing import Turn, extract_reasoning_text, split_thinking
from .tools import codex_tools, gemini_tools, system_prompt, tools_spec

_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,120}$")
# Gemini model ids are interpolated into the URL path (`models/{id}:generateContent`): no "/" or ":".
_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_MAX_HTTP_BYTES = 16 * 1024 * 1024
_MAX_ERR_BYTES = 256 * 1024


_OPENER = urllib.request.build_opener(qc.NoRedirectHandler())


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host or not parsed.netloc:
        raise ValueError(f"Unsupported or invalid provider URL: {url!r}")
    if parsed.scheme == "https":
        return url
    if parsed.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return url
    raise ValueError(f"Provider URL must use https:// (http:// only for localhost): {url!r}")


def _validate_model_id(model: str) -> str:
    clean = (model or "").strip()
    if not clean or ".." in clean or not _SAFE_MODEL_RE.fullmatch(clean):
        raise ValueError(f"Invalid model identifier: {model!r}")
    return clean


def _validate_gemini_model_id(model: str) -> str:
    """Strict id for the Gemini REST path; accepts the API's own "models/<id>" spelling."""
    clean = (model or "").strip()
    if clean.startswith("models/"):
        clean = clean[len("models/"):]
    if not clean or ".." in clean or not _GEMINI_MODEL_RE.fullmatch(clean):
        raise ValueError(f"Invalid Gemini model identifier: {model!r}")
    return clean


def http_post_json(url: str, headers: dict, payload: dict, timeout: int = 45) -> tuple[int, str]:
    _validate_http_url(url)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(_MAX_HTTP_BYTES).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read(_MAX_ERR_BYTES).decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError(tr("Network error: {error}", error=exc)) from exc


# Backwards-compatible export name
curl_post_json = http_post_json


def stream_chat_completion(url: str, headers: dict, payload: dict, turn: Turn) -> tuple[int, dict | str]:
    _validate_http_url(url)
    req = urllib.request.Request(
        url,
        data=json.dumps({**payload, "stream": True}).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    content, reasoning, tool_calls, other = [], [], {}, []
    saw_sse, last_emit, total_bytes = False, 0.0, 0
    try:
        resp_cm = _OPENER.open(req, timeout=180)
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read(_MAX_ERR_BYTES).decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError(tr("Network error: {error}", error=exc)) from exc

    with resp_cm as resp:
        for raw in resp:
            total_bytes += len(raw)
            if total_bytes > _MAX_HTTP_BYTES:
                raise RuntimeError("AI provider response exceeded size limit")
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
                return 400, json.dumps(evt)
            delta = (evt.get("choices") or [{}])[0].get("delta") or {}
            r_chunk = extract_reasoning_text(delta)
            if r_chunk:
                reasoning.append(r_chunk)
            if delta.get("content"):
                content.append(delta["content"])
            for tc in delta.get("tool_calls") or []:
                try:
                    tc_idx = int(tc.get("index", 0))
                except (TypeError, ValueError):
                    tc_idx = 0
                slot = tool_calls.setdefault(
                    tc_idx,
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
                turn.emit(tr("Writing…") if visible else tr("Thinking…"), visible, thinking)

    if not saw_sse and other:
        try:
            parsed = json.loads("\n".join(other))
            if isinstance(parsed, dict) and "choices" in parsed:
                return 200, parsed
        except ValueError:
            pass
        return 400, "\n".join(other)
    msg: dict = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        msg["reasoning_content"] = "".join(reasoning)
    if tool_calls:
        msg["tool_calls"] = [tool_calls[k] for k in sorted(tool_calls)]
    return 200, {"choices": [{"message": msg}]}


def chat_completion(url: str, headers: dict, model: str, messages: list, tools: bool, turn: Turn) -> dict:
    payload: dict = {"model": model, "messages": messages}
    spec = tools_spec(allow_system_actions=turn.allow_system_actions, allow_memory_writes=turn.allow_memory_writes) if tools else []
    if spec:
        payload.update(tools=spec, tool_choice="auto")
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
    res["_used_native_tools"] = bool(payload.get("tools"))
    return res


def _execute_tool(turn: Turn, name: str, args: dict) -> str:
    if name == "save_memory":
        saved = turn.save_memory(str(args.get("title") or "Note"), str(args.get("content") or ""))
        if not saved.get("ok"):
            return str(saved.get("error") or "Memory write blocked.")
        return f"Saved memory to ~/ai-memory/{saved.get('filename', 'note.md')}"
    if name == "run_system_command":
        out, code = turn.run_command(str(args.get("description") or ""), str(args.get("command") or ""))
        return f"Exit code: {code}\nOutput:\n{out}"
    return "Unknown tool"


def run_openai_compatible(turn: Turn, url: str, headers: dict, messages: list, tools: bool) -> dict:
    for round_no in range(5):
        final_round = round_no == 4
        turn.step("status", tr("Sent to {model}", model=turn.model) if round_no == 0 else tr("{model} read the results", model=turn.model))
        turn.emit(tr("Waiting for {model}…", model=turn.model) if round_no == 0 else tr("{model} is reading the results…", model=turn.model))
        resp = chat_completion(url, headers, turn.model, messages, tools and not final_round, turn)
        used_native = bool(resp.get("_used_native_tools"))
        msg = (resp.get("choices") or [{}])[0].get("message") or {}
        turn.add_thinking(extract_reasoning_text(msg), tr("Reasoning"))
        calls = msg.get("tool_calls") or []
        raw_content = msg.get("content") or ""

        if calls and not final_round:
            turn.add_text_with_tools(raw_content, tr("Interim answer"), parse_tools=False, keep_text_if_tools=False)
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

        allow_fallback_parse = tools and not used_native and not final_round
        _, text_calls = turn.add_text_with_tools(
            raw_content,
            tr("Answer"),
            parse_tools=allow_fallback_parse,
            keep_text_if_tools=not allow_fallback_parse,
        )
        if allow_fallback_parse and text_calls:
            outputs = [f"Tool `{tname}`:\n{_execute_tool(turn, tname, targs)}" for tname, targs in text_calls[:4]]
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
    raw_candidates = ["gemini-3.5-flash" if search else turn.model, "gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.8-flash"]
    candidates = []
    for c in dict.fromkeys(raw_candidates):
        try:
            candidates.append(_validate_gemini_model_id(c))
        except ValueError:
            continue
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        raise ValueError(f"Invalid Gemini model identifier: {turn.model!r}")

    contents = [{"role": "user" if h.get("role") == "user" else "model", "parts": [{"text": h["text"]}]} for h in history[:-1][-8:] if h.get("text")]
    if search and tools and turn.allow_system_actions:
        prompt += "\n\n[System Commands]\nIf needed, one line per command: EXEC_CMD: <Short description> || <Bash command>"
    contents.append({"role": "user", "parts": [{"text": prompt}] + ([{"inline_data": {"mime_type": "image/jpeg", "data": image}}] if image else [])})

    include_thoughts = True
    gem_headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    for round_no in range(4):
        final_round = round_no == 3
        payload: dict = {
            "systemInstruction": {"parts": [{"text": system_prompt("xml" if search else "native", needs_title=turn.needs_title)}]},
            "contents": contents,
        }
        if include_thoughts:
            payload["generationConfig"] = {"thinkingConfig": {"includeThoughts": True}}
        if search:
            payload["tools"] = [{"google_search": {}}]
        elif tools and not final_round:
            gtools = gemini_tools(allow_system_actions=turn.allow_system_actions, allow_memory_writes=turn.allow_memory_writes)
            if gtools:
                payload["tools"] = gtools
        resp, last_err = None, ""
        for model in candidates:
            turn.step("status", tr("Sent to {model}", model=model) if round_no == 0 else tr("{model} read the results", model=model))
            turn.emit(tr("Waiting for {model}…", model=model) if round_no == 0 else tr("{model} is reading the results…", model=model))
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                code, body = http_post_json(url, gem_headers, payload, timeout=45)
                if code == 400 and include_thoughts and "thinking" in body.lower():
                    include_thoughts = False
                    payload.pop("generationConfig", None)
                    code, body = http_post_json(url, gem_headers, payload, timeout=45)
            except RuntimeError as exc:
                last_err = str(exc)
                continue
            if code == 200:
                try:
                    parsed_resp = json.loads(body)
                except ValueError:
                    last_err = f"Invalid JSON response from Gemini ({model})"
                    continue
                if isinstance(parsed_resp, dict):
                    resp, candidates = parsed_resp, [model] + [c for c in candidates if c != model]
                    break
                last_err = f"Unexpected JSON payload from Gemini ({model})"
                continue
            last_err = f"HTTP {code} ({model}): {body[:300]}"
            if code not in (400, 404, 429, 500, 502, 503, 504):
                break
        if not resp:
            if turn.actions:
                return turn.finish((turn.text + "\n\n" if turn.text else "") + tr("The commands were run, but the model did not send a summary."))
            if search and "HTTP 429" in last_err:
                raise RuntimeError(tr("The Google Search limit is used up: https://ai.dev/rate-limit"))
            raise RuntimeError(last_err or tr("Gemini didn't respond"))

        cand = (resp.get("candidates") or [{}])[0]
        content = cand.get("content") or {}
        parts = content.get("parts") or []
        turn.add_thinking("\n".join(p.get("text", "") for p in parts if p.get("thought")), tr("Reasoning"))
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        raw_text = "\n".join(p.get("text", "") for p in parts if p.get("text") and not p.get("thought"))
        allow_fallback_parse = search and tools and not calls and not final_round
        _, text_calls = turn.add_text_with_tools(
            raw_text,
            tr("Interim answer"),
            parse_tools=allow_fallback_parse,
            keep_text_if_tools=not allow_fallback_parse,
        )
        sources = list(
            dict.fromkeys(
                ((c.get("web") or {}).get("uri"), (c.get("web") or {}).get("title"))
                for c in (cand.get("groundingMetadata") or {}).get("groundingChunks", [])
            )
        )
        if sources:
            turn.sections.append("**Sources**\n" + "\n".join(f"- [{t or u}]({u})" for u, t in sources[:6] if u))

        if (not calls or final_round) and not (allow_fallback_parse and text_calls):
            return turn.finish()
        contents.append(content)
        responses, outputs = [], []
        for call in calls:
            args = call.get("args") or {}
            cname = str(call.get("name") or "")
            if cname == "save_memory":
                saved = turn.save_memory(str(args.get("title") or "Note"), str(args.get("content") or ""))
                responses.append(
                    {
                        "functionResponse": {
                            "name": "save_memory",
                            "response": {
                                "ok": bool(saved.get("ok")),
                                "filename": saved.get("filename", ""),
                                "error": saved.get("error", ""),
                            },
                        }
                    }
                )
            elif cname == "run_system_command":
                out, code = turn.run_command(str(args.get("description") or ""), str(args.get("command") or ""))
                responses.append({"functionResponse": {"name": "run_system_command", "response": {"exit_code": code, "output": out}}})
            else:
                responses.append({"functionResponse": {"name": cname or "unknown", "response": {"error": f"Unknown tool: {cname}"}}})
        if not calls:
            for tname, targs in text_calls[:4]:
                outputs.append(f"Tool `{tname}`:\n{_execute_tool(turn, tname, targs)}")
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

    ctools = codex_tools(allow_system_actions=turn.allow_system_actions, allow_memory_writes=turn.allow_memory_writes) if tools else []
    has_tools = bool(ctools)

    for cand in candidates:
        for use_tools, use_reasoning in ((has_tools, True), (has_tools, False), (False, False)):
            if not has_tools and use_tools:
                continue
            payload: dict = {
                "model": cand,
                "instructions": instructions or system_prompt("native" if use_tools else "xml", needs_title=turn.needs_title),
                "input": input_items,
                "stream": True,
                "store": False,
            }
            if use_tools:
                payload["tools"] = ctools
            if use_reasoning:
                payload["reasoning"] = {"summary": "auto"}

            req = urllib.request.Request(
                "https://chatgpt.com/backend-api/codex/responses",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            deltas: list[str] = []
            reasoning_parts: list[str] = []
            func_calls: list[dict] = []
            raw_other: list[str] = []
            final_text = ""
            last_emit = 0.0

            try:
                total_codex_bytes = 0
                with _OPENER.open(req, timeout=120) as resp:
                    for raw_line in resp:
                        total_codex_bytes += len(raw_line)
                        if total_codex_bytes > _MAX_HTTP_BYTES:
                            raise RuntimeError("Codex stream exceeded size limit")
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            raw_other.append(line)
                            continue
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
                            turn.emit(tr("Writing…") if visible else tr("Thinking…"), visible, thinking)
            except urllib.error.HTTPError as exc:
                with exc:
                    err_text = exc.read(_MAX_ERR_BYTES).decode("utf-8", errors="replace")
                if exc.code == 401:
                    raise PermissionError(err_text[:300]) from exc
                raw_other.append(err_text)
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_err = RuntimeError(tr("Network error: {error}", error=exc))
                continue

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
    return {"text": tr("The model didn't send an answer."), "reasoning": "", "tool_calls": [], "used_native_tools": False}


def run_codex_oauth(
    turn: Turn,
    oauth: dict,
    prompt: str,
    image: str | None,
    tools: bool,
    *,
    history: list | None = None,
) -> dict:
    token = oauth["access_token"]
    input_items: list[dict] = []
    for h in (history or [])[:-1][-10:]:
        role = h.get("role")
        txt = (h.get("text") or "").strip()
        if not txt or role not in ("user", "assistant"):
            continue
        item_type = "input_text" if role == "user" else "output_text"
        input_items.append({"role": role, "content": [{"type": item_type, "text": txt}]})
    content = [{"type": "input_text", "text": prompt}] + ([{"type": "input_image", "image_url": f"data:image/jpeg;base64,{image}"}] if image else [])
    input_items.append({"role": "user", "content": content})

    for round_no in range(5):
        final_round = round_no == 4
        turn.step("status", tr("Sent to {model}", model=turn.model) if round_no == 0 else tr("{model} read the results", model=turn.model))
        turn.emit(tr("Waiting for {model}…", model=turn.model) if round_no == 0 else tr("{model} is reading the results…", model=turn.model))
        try:
            res = call_codex(token, oauth.get("account_id", ""), turn.model, input_items, turn, tools=tools and not final_round)
        except PermissionError:
            token = refresh_oauth_token(oauth.get("refresh_token") or "") or ""
            if not token and oauth.get("borrowed"):
                raise RuntimeError(tr("The sign-in of the Codex CLI has expired. Start codex once, or sign in here on the PC."))
            if not token:
                raise RuntimeError(tr("Your OpenAI sign-in has expired. Sign in again on the PC."))
            res = call_codex(token, oauth.get("account_id", ""), turn.model, input_items, turn, tools=tools and not final_round)

        turn.add_thinking(res.get("reasoning") or "", tr("Reasoning"))
        native_calls = res.get("tool_calls") or []
        raw_text = res.get("text") or ""

        if native_calls and not final_round:
            turn.add_text_with_tools(raw_text, tr("Interim answer"), parse_tools=False, keep_text_if_tools=False)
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

        allow_fallback_parse = tools and not res.get("used_native_tools") and not final_round
        _, text_calls = turn.add_text_with_tools(
            raw_text,
            tr("Interim answer"),
            parse_tools=allow_fallback_parse,
            keep_text_if_tools=not allow_fallback_parse,
        )
        if allow_fallback_parse and text_calls:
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
