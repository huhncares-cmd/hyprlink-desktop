"""Authenticated HTTPS/JSON API server and LAN UDP discovery daemon for HyprLink."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import http.server
import json
import os
import signal
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from . import common as qc
from . import config
from . import desktop as desk
from . import security as sec
from . import terminal as term
from .version import APP_NAME, SERVICE_ID, VERSION

PKG_DIR = Path(__file__).resolve().parent
WEB_INDEX = PKG_DIR / "web" / "index.html"
MAX_BODY = 48 * 1024 * 1024
LIMITER = sec.RateLimiter()

_CHAT_LOCK = threading.Lock()
_CHAT_BUSY = False

REMOTE_CONFIG_KEYS = ("provider", "model", "provider_models", "screen_context", "attach_screenshot", "system_actions")

MEDIA_ACTION_ALIASES = {
    "vol_up": "volume_up",
    "volume_up": "volume_up",
    "vol_down": "volume_down",
    "volume_down": "volume_down",
    "vol_mute": "mute",
    "volume_mute": "mute",
    "media_play_pause": "play_pause",
    "media_next": "next",
    "media_prev": "prev",
}


def run_agent(args: list[str], timeout: int = 180) -> dict:
    cmd = config.ai_agent_cmd()
    if not cmd or not config.ai_enabled():
        return {"ok": False, "ai_disabled": True, "error": "AI assistant is disabled."}
    try:
        out = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=timeout, env=qc.wayland_env()).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"AI agent error: {exc}"}
    try:
        return json.loads(out)
    except ValueError:
        return {"ok": False, "error": "AI agent returned no data"}


def public_ai_state(state: dict) -> dict:
    cfg = state.get("config")
    if isinstance(cfg, dict):
        keys = cfg.get("api_keys") or {}
        state["config"] = {k: v for k, v in cfg.items() if k not in ("api_key", "api_keys")}
        state["config"]["api_keys_set"] = {k: bool(v) for k, v in keys.items()}
    state["busy"] = _CHAT_BUSY
    return state


def _ai_disabled_response():
    return 503, {"ok": False, "ai_disabled": True, "error": "AI assistant is disabled on the desktop."}


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------
ROUTES: dict[tuple[str, str], tuple] = {}


def route(method: str, path: str, auth: bool = True, vault: bool = False, module: str | None = None):
    def deco(fn):
        ROUTES[(method, path)] = (fn, auth, vault, module)
        return fn
    return deco


class Request:
    def __init__(self, handler: "Handler", query: dict, body: dict):
        self.h, self.query, self.body = handler, query, body
        self.ip = handler.client_address[0]

    def q(self, key: str, default: str = "") -> str:
        return (self.query.get(key, [default])[0] or default).strip()

    def b(self, key: str, default=""):
        return self.body.get(key, default)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HyprLink"
    sys_version = ""
    timeout = 60

    def log_message(self, *_args) -> None:
        pass

    def send_bytes(self, code: int, data: bytes, ctype: str, headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code: int, payload: dict) -> None:
        self.send_bytes(code, desk.json_dumps(payload), "application/json; charset=utf-8")

    def send_file(self, path: Path) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Content-Disposition", qc.content_disposition("attachment", path.name))
        self.end_headers()
        with path.open("rb") as fh:
            while chunk := fh.read(256 * 1024):
                self.wfile.write(chunk)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _read_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            self.send_json(413, {"ok": False, "error": "Request body too large"})
            return None
        if length == 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    def _authorized(self, query: dict) -> bool:
        cfg = sec.load_config()
        header = (self.headers.get("Authorization") or "").strip()
        if header.lower().startswith("bearer "):
            return sec.verify_session_token(header[7:].strip(), cfg)
        if header.lower().startswith("basic "):
            try:
                user, _, password = base64.b64decode(header[6:]).decode("utf-8", errors="replace").partition(":")
            except ValueError:
                return False
            return sec.verify_password(user, password, cfg)
        return sec.verify_session_token((query.get("token") or [""])[0], cfg)

    def vault_open(self, body: dict) -> bool:
        token = (self.headers.get("X-Shell-Token") or str(body.get("shell_token") or "")).strip()
        return sec.verify_shell_token(token, sec.load_config())

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        body = self._read_body() if method == "POST" else {}
        if body is None:
            return
        entry = ROUTES.get((method, parsed.path))
        if not entry:
            self.send_json(404, {"ok": False, "error": f"Unknown endpoint: {parsed.path}"})
            return
        fn, needs_auth, needs_vault, req_module = entry
        ip = self.client_address[0]
        if needs_auth:
            if LIMITER.blocked(ip):
                self.send_json(429, {"ok": False, "error": "Too many failed attempts — please try again later."})
                return
            if not self._authorized(query):
                LIMITER.fail(ip)
                self.send_json(401, {"ok": False, "error": "Not signed in."})
                return
        if req_module and not config.module_enabled(req_module):
            self.send_json(
                403,
                {"ok": False, "feature_disabled": True, "module": req_module, "error": f"Module '{req_module}' is disabled on desktop."},
            )
            return
        if needs_vault and not self.vault_open(body):
            self.send_json(403, {"ok": False, "requires_2fa": True, "shell_locked": True, "error": "Vault is locked."})
            return
        try:
            result = fn(Request(self, query, body))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            self.send_json(500, {"ok": False, "error": str(exc)[:300]})
            return
        if result is not None:
            code, payload = result if isinstance(result, tuple) else (200, result)
            self.send_json(code, payload)


# ---------------------------------------------------------------------------
# Public endpoints
# ---------------------------------------------------------------------------
@route("GET", "/", auth=False)
def web_app(r: Request):
    html = WEB_INDEX.read_text(encoding="utf-8").replace("__USER__", sec.CURRENT_USER)
    r.h.send_bytes(200, html.encode(), "text/html; charset=utf-8", {"Content-Security-Policy": "default-src 'self' 'unsafe-inline'"})


@route("GET", "/apk", auth=False)
def apk(r: Request):
    ucfg = config.load_user_config()
    candidates = [
        Path(str(ucfg.get("apk_path") or sec.load_config().get("apk_path") or "/nonexistent")).expanduser(),
        config.shared_dir() / "hyprlink-release.apk",
    ]
    apk_path = next((p for p in candidates if p.is_file()), None)
    if not apk_path:
        return 404, {"ok": False, "error": "APK not found"}
    r.h.send_file(apk_path)


@route("GET", "/api/v1/health", auth=False)
def health(r: Request):
    cfg = sec.load_config()
    return {
        "ok": True,
        "service": SERVICE_ID,
        "app": APP_NAME,
        "version": VERSION,
        "hostname": socket.gethostname(),
        "username": sec.CURRENT_USER,
        "auth_mode": "linux_pam",
        "busy": _CHAT_BUSY,
        "port": int(cfg.get("port", sec.DEFAULT_PORT)),
        "ips": lan_ips(),
        "cert_sha256": sec.ensure_tls()[2],
        "capabilities": config.capabilities(),
    }


@route("POST", "/api/v1/auth/login", auth=False)
def login(r: Request):
    if LIMITER.blocked(r.ip):
        return 429, {"ok": False, "error": "Too many failed attempts — please try again later."}
    cfg = sec.load_config()
    if not sec.verify_password(str(r.b("username") or sec.CURRENT_USER).strip(), str(r.b("password") or ""), cfg):
        LIMITER.fail(r.ip)
        return 401, {"ok": False, "error": "Invalid username or password."}
    token = sec.create_session_token(cfg, int(r.b("ttl_seconds") or sec.SESSION_TTL))
    return {
        "ok": True,
        "token": token,
        "token_type": "Bearer",
        "expires_in": sec.SESSION_TTL,
        "username": sec.CURRENT_USER,
        "hostname": socket.gethostname(),
        "uid": os.getuid(),
    }


# ---------------------------------------------------------------------------
# Session & optional assistant
# ---------------------------------------------------------------------------
@route("POST", "/api/v1/auth/logout")
def logout(r: Request):
    sec.rotate_secret()
    return {"ok": True, "message": "All sessions signed out."}


@route("GET", "/api/v1/auth/me")
def me(r: Request):
    return {"ok": True, "user": {"username": sec.CURRENT_USER, "uid": os.getuid(), "hostname": socket.gethostname()}}


_AI_PRIVATE_KEYS = ("history", "sessions", "memories", "session", "oauth")


@route("GET", "/api/v1/status")
def status(r: Request):
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    if caps["ai"]:
        state = public_ai_state(run_agent(["--status"]))
        if not r.h.vault_open({}):
            state = {k: v for k, v in state.items() if k not in _AI_PRIVATE_KEYS}
            state["ai_locked"] = True
    else:
        state = {"ok": True, "busy": False, "ai_disabled": True, "ai_locked": True}
    state.update(
        user={"username": sec.CURRENT_USER, "hostname": socket.gethostname()},
        kde_devices=desk.kde_devices(),
        theme=desk.theme_palette(),
        media=desk.media_state(),
        lan_ips=lan_ips(),
        port=int(sec.load_config().get("port", sec.DEFAULT_PORT)),
        capabilities=caps,
    )
    return state


@route("POST", "/api/v1/chat", vault=True)
def chat(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    prompt = str(r.b("prompt") or r.b("message") or "").strip()
    if not prompt:
        return 400, {"ok": False, "error": "Field 'prompt' is required."}
    overrides = {k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body}
    if overrides:
        run_agent(["--save-config", json.dumps(overrides)])
    args = ["--send", prompt] + (["--session", str(r.b("session_id"))] if r.b("session_id") else [])
    notify_kde = bool(r.b("kde_notify", False))

    def work() -> dict:
        global _CHAT_BUSY
        with _CHAT_LOCK:
            _CHAT_BUSY = True
            try:
                res = run_agent(args, timeout=240)
            finally:
                _CHAT_BUSY = False
        if notify_kde and res.get("history"):
            desk.kde_push(str(r.b("kde_device") or ""), text=res["history"][-1].get("text", "")[:1500])
        return res

    if r.b("async", False):
        if _CHAT_BUSY:
            return 409, {"ok": False, "error": "Assistant is busy with another request."}
        threading.Thread(target=work, daemon=True).start()
        return 202, {"ok": True, "accepted": True}
    res = public_ai_state(work())
    return {"ok": res.get("ok", True), "reply": (res.get("history") or [{}])[-1], "history": res.get("history", [])}


@route("GET", "/api/v1/live")
def live(r: Request):
    battery, charging = r.q("battery"), r.q("charging").lower()
    desk.update_phone(
        ip=r.ip,
        name=r.q("model"),
        battery=int(battery) if battery.isdigit() else None,
        charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
    )
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    mods = caps.get("modules") or {}
    live_state = qc.read_json(config.runtime_dir() / "ai-live.json", None) if (caps["ai"] and r.h.vault_open({})) else None
    return {
        "ok": True,
        "busy": _CHAT_BUSY if caps["ai"] else False,
        "live": live_state,
        "capabilities": caps,
        "media": desk.media_state() if mods.get("media", True) else {},
        "active_window": desk.active_window_brief() if mods.get("macropad", True) else {},
        "clipboard": desk.clipboard_live_state() if mods.get("clipboard", True) else {"seq": 0, "kind": "text", "text": ""},
        "desktop_push": desk.take_pending_pushes(),
    }


@route("GET", "/api/v1/macros", module="macropad")
def get_macros(r: Request):
    return {"ok": True, "macros": desk.list_macros()}


@route("POST", "/api/v1/macros", module="macropad")
def post_macros(r: Request):
    act = str(r.b("action") or "save").strip().lower()
    if act == "delete":
        return {"ok": True, "macros": desk.delete_macro(str(r.b("id") or ""))}
    return {"ok": True, "macros": desk.save_macro(r.body)}


@route("GET", "/api/v1/stream", vault=True)
def stream(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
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
            msg = {"type": "idle", "busy": _CHAT_BUSY}
        if msg:
            h.wfile.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode())
            h.wfile.flush()
        time.sleep(0.5)


@route("POST", "/api/v1/clear", vault=True)
def clear_chat(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    return public_ai_state(run_agent(["--clear"]))


@route("GET", "/api/v1/sessions", vault=True)
def sessions(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    return run_agent(["--sessions", "--query", r.q("q")[:200]], timeout=15)


@route("POST", "/api/v1/sessions", vault=True)
def session_action(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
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
        return _ai_disabled_response()
    return public_ai_state(run_agent(["--save-config", json.dumps({k: r.body[k] for k in REMOTE_CONFIG_KEYS if k in r.body})]))


@route("POST", "/api/v1/models/fetch", vault=True)
def models_fetch(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    return public_ai_state(run_agent(["--fetch-models"], timeout=45))


@route("GET", "/api/v1/memory", vault=True)
def memory_list(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    return run_agent(["--list-memories"], timeout=10)


@route("POST", "/api/v1/memory", vault=True)
def memory_save(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    res = run_agent(["--save-memory", json.dumps({"title": r.b("title"), "content": r.b("content")})], timeout=10)
    return (200 if res.get("ok") else 400), res


@route("POST", "/api/v1/memory/delete", vault=True)
def memory_delete(r: Request):
    if not config.ai_enabled():
        return _ai_disabled_response()
    return run_agent(["--delete-memory", str(r.b("filename") or "")], timeout=10)


# ---------------------------------------------------------------------------
# Desktop control
# ---------------------------------------------------------------------------
@route("GET", "/api/v1/theme")
def theme(r: Request):
    return {"ok": True, "theme": desk.theme_palette()}


@route("GET", "/api/v1/media")
def media(r: Request):
    return desk.media_state()


@route("GET", "/api/v1/media/wait")
def media_wait(r: Request):
    battery, charging = r.q("battery"), r.q("charging").lower()
    if battery.isdigit() or charging in ("1", "true", "0", "false") or r.q("model"):
        desk.update_phone(
            ip=r.ip,
            name=r.q("model"),
            battery=int(battery) if battery.isdigit() else None,
            charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
        )
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    try:
        timeout = float(r.q("timeout", "25"))
    except ValueError:
        timeout = 25.0
    try:
        clip_seq = int(r.q("clip_seq", "-1"))
    except ValueError:
        clip_seq = -1
    return desk.wait_for_media_change(r.q("since")[:32], timeout, clip_seq)


@route("GET", "/api/v1/media/art", module="media")
def media_art(r: Request):
    art = desk.media_art()
    if not art:
        return 404, {"ok": False, "error": "No cover art"}
    r.h.send_bytes(200, art[0], art[1])


@route("POST", "/api/v1/media", module="media")
def media_control(r: Request):
    volume, position = r.b("volume", None), r.b("position", None)
    return desk.media_control(
        str(r.b("action") or ""),
        int(round(float(volume))) if volume is not None else None,
        float(position) if position is not None else None,
    )


@route("GET", "/api/v1/display", module="media")
def display(r: Request):
    return {"ok": True, "brightness": desk.brightness()}


@route("POST", "/api/v1/display", module="media")
def display_set(r: Request):
    return {"ok": True, "brightness": desk.brightness(int(r.b("brightness", 50)))}


@route("POST", "/api/v1/input/mouse")
def input_mouse(r: Request):
    is_screen_click = r.b("norm_x", None) is not None and r.b("norm_y", None) is not None
    if is_screen_click:
        if not (config.module_enabled("screen") or config.module_enabled("trackpad")):
            return 403, {"ok": False, "feature_disabled": True, "module": "screen", "error": "Live screen input is disabled on desktop."}
    elif not config.module_enabled("trackpad"):
        return 403, {"ok": False, "feature_disabled": True, "module": "trackpad", "error": "Trackpad is disabled on desktop."}
    ok, coords = True, None
    if is_screen_click:
        coords = desk.move_cursor_normalized(float(r.b("norm_x")), float(r.b("norm_y")), str(r.b("output") or "")[:32] or None)
        ok = coords is not None
        time.sleep(0.02)
    dx, dy = float(r.b("dx") or 0), float(r.b("dy") or 0)
    sy, sx = float(r.b("scroll_y") or 0), float(r.b("scroll_x") or 0)
    if dx or dy:
        ok = desk.UINPUT.move(dx, dy) and ok
    if sy or sx:
        ok = desk.UINPUT.scroll(sy, sx) and ok
    if r.b("button"):
        ok = desk.UINPUT.click(str(r.b("button")), str(r.b("action") or "click")) and ok
    return {"ok": ok, "coords": coords}


@route("POST", "/api/v1/input/keyboard", module="keyboard")
def input_keyboard(r: Request):
    mods = r.b("modifiers", None) or r.b("mods", None) or []
    ok = True
    if r.b("text"):
        ok = desk.UINPUT.type_text(str(r.b("text")))
    elif r.b("key"):
        ok = desk.UINPUT.key(str(r.b("key")), [str(m) for m in mods] if isinstance(mods, list) else [])
    if r.b("enter", False) and (r.b("text") or not r.b("key")):
        ok = desk.UINPUT.key("enter") and ok
    return {"ok": ok}


@route("POST", "/api/v1/desktop/action")
def desktop_action(r: Request):
    action = str(r.b("action") or "").strip()
    if action.startswith("workspace_") and action[10:].isdigit():
        if not config.module_enabled("workspaces"):
            return 403, {"ok": False, "feature_disabled": True, "module": "workspaces", "error": "Workspaces are disabled on desktop."}
        ws = int(action[10:])
        if 1 <= ws <= 10:
            return {"ok": qc.hypr_action("workspace", workspace=ws), "action": action}
    if action in MEDIA_ACTION_ALIASES:
        if not (config.module_enabled("media") or config.module_enabled("quick_actions")):
            return 403, {"ok": False, "feature_disabled": True, "module": "media", "error": "Media controls are disabled on desktop."}
        desk.media_control(MEDIA_ACTION_ALIASES[action])
        return {"ok": True, "action": action}
    if not config.module_enabled("quick_actions"):
        return 403, {"ok": False, "feature_disabled": True, "module": "quick_actions", "error": "Quick actions are disabled on desktop."}
    if action in ("monitors_on", "fullscreen", "close_window"):
        return {"ok": qc.hypr_action(action), "action": action}
    actions_map = config.desktop_actions_map()
    if action not in actions_map:
        return 400, {"ok": False, "error": f"Unknown desktop action: {action}"}
    res = qc.run(actions_map[action], timeout=8)
    return {
        "ok": bool(res and res.returncode == 0),
        "action": action,
        "theme": desk.theme_palette() if action == "toggle_theme" else None,
    }


@route("GET", "/api/v1/windows", module="windows")
def windows(r: Request):
    return {"ok": True, "windows": desk.hypr_windows(), "processes": desk.top_processes()}


@route("POST", "/api/v1/windows/action", module="windows")
def window_action(r: Request):
    action = str(r.b("action") or "")
    if action == "kill_process":
        if not r.h.vault_open(r.body):
            return 403, {"ok": False, "requires_2fa": True, "error": "Vault is locked."}
        pid = int(r.b("pid") or 0)
        proc = Path(f"/proc/{pid}")
        if pid <= 1 or not proc.exists() or proc.stat().st_uid != os.getuid():
            return 400, {"ok": False, "error": "Invalid PID"}
        os.kill(pid, signal.SIGKILL if r.b("force") else signal.SIGTERM)
        sec.audit(r.ip, "KILL_PROCESS", str(pid))
        time.sleep(0.15)
    elif not desk.window_action(action, str(r.b("address") or ""), int(r.b("workspace") or 1)):
        return 400, {"ok": False, "error": f"Window action failed: {action}"}
    time.sleep(0.1)
    return {"ok": True, "action": action, "windows": desk.hypr_windows(), "processes": desk.top_processes()}


@route("GET", "/api/v1/system", module="windows")
def system(r: Request):
    return {"ok": True, "busy": _CHAT_BUSY, **desk.system_info()}


@route("GET", "/api/v1/screenshot.jpg", vault=True, module="screen")
def screenshot(r: Request):
    try:
        scale, quality = float(r.q("scale", "1")), int(r.q("q", "75"))
    except ValueError:
        scale, quality = 1.0, 75
    data = desk.screenshot_jpeg(scale, quality, r.q("output")[:32] or None)
    if not data:
        return 500, {"ok": False, "error": "Screenshot failed"}
    r.h.send_bytes(200, data, "image/jpeg")


@route("GET", "/api/v1/screen/stream", vault=True, module="screen")
def screen_stream(r: Request):
    try:
        scale = float(r.q("scale", "0.75"))
        quality = int(r.q("q", "55"))
        max_fps = max(1, min(25, int(r.q("fps", "15"))))
    except ValueError:
        scale, quality, max_fps = 0.75, 55, 15
    output_req = r.q("output")[:32] or None
    min_interval = 1.0 / max_fps
    boundary = b"hyprframe"

    h = r.h
    h.close_connection = True
    try:
        h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    h.send_response(200)
    h.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={boundary.decode()}")
    h.send_header("Cache-Control", "no-store, no-cache")
    h.send_header("Connection", "close")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()

    env = qc.wayland_env()
    mon = desk.resolve_monitor(output_req)
    out_name = str(mon["name"]) if mon else None
    eff_scale = desk._fast_grim_scale(mon, scale)
    last_mon_check = time.monotonic()
    last_vault_check = last_mon_check

    def capture(name: str | None, sc: float) -> bytes | None:
        return desk.screenshot_jpeg(sc, quality, None, env=env, resolved_output=name, snap_scale=False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(capture, out_name, eff_scale)
        try:
            while True:
                t0 = time.monotonic()
                if t0 - last_vault_check >= 3.0:
                    last_vault_check = t0
                    if not h.vault_open({}):
                        break
                if output_req == "focused" and t0 - last_mon_check >= 1.5:
                    last_mon_check = t0
                    mon = desk.resolve_monitor(output_req)
                    out_name = str(mon["name"]) if mon else None
                    eff_scale = desk._fast_grim_scale(mon, scale)

                frame = pending.result(timeout=5.0)
                pending = pool.submit(capture, out_name, eff_scale)
                if frame:
                    header = (
                        b"--" + boundary + b"\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n"
                    )
                    h.wfile.write(header)
                    h.wfile.write(frame)
                    h.wfile.write(b"\r\n")
                    h.wfile.flush()
                else:
                    time.sleep(0.25)

                elapsed = time.monotonic() - t0
                if elapsed < min_interval:
                    time.sleep(min_interval - elapsed)
        except (BrokenPipeError, ConnectionResetError, OSError, ssl.SSLError, TimeoutError):
            pass


@route("GET", "/api/v1/audio/stream", vault=True, module="screen")
def audio_stream(r: Request):
    try:
        rate = max(16000, min(48000, int(r.q("rate", "48000"))))
        channels = 1 if int(r.q("channels", "2")) == 1 else 2
    except ValueError:
        rate, channels = 48000, 2

    proc = desk.start_desktop_audio_stream(rate=rate, channels=channels)
    if not proc or not proc.stdout:
        return 503, {"ok": False, "error": "PipeWire audio capture unavailable"}

    h = r.h
    h.close_connection = True
    try:
        h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    h.send_response(200)
    h.send_header("Content-Type", f"audio/L16; rate={rate}; channels={channels}")
    h.send_header("Cache-Control", "no-store, no-cache")
    h.send_header("Connection", "close")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()

    chunk_size = max(1024, (rate * channels * 2) // 50)
    last_vault_check = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            if now - last_vault_check >= 4.0:
                last_vault_check = now
                if not h.vault_open({}):
                    break
            data = proc.stdout.read(chunk_size)
            if not data:
                break
            h.wfile.write(data)
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError, ssl.SSLError):
        pass
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


@route("GET", "/api/v1/calendar")
def calendar(r: Request):
    cmd = config.calendar_agent_cmd()
    if not cmd:
        return 503, {"ok": False, "error": "Calendar integration is not configured."}
    out = subprocess.run([*cmd, "--status"], capture_output=True, text=True, timeout=25, env=qc.wayland_env()).stdout
    return json.loads(out or "{}")


@route("POST", "/api/v1/calendar/event")
def calendar_event(r: Request):
    cmd = config.calendar_agent_cmd()
    if not cmd:
        return 503, {"ok": False, "error": "Calendar integration is not configured."}
    payload = json.dumps({k: str(r.body.get(k) or "")[:200] for k in ("title", "date", "start", "end", "location")})
    out = subprocess.run([*cmd, "--add-event", payload], capture_output=True, text=True, timeout=20, env=qc.wayland_env()).stdout
    return json.loads(out or "{}")


@route("GET", "/api/v1/kdeconnect")
def kdeconnect(r: Request):
    return {"ok": True, "devices": desk.kde_devices()}


@route("POST", "/api/v1/kdeconnect/push")
def kdeconnect_push(r: Request):
    res = desk.kde_push(str(r.b("device_id") or ""), str(r.b("text") or ""), str(r.b("url") or ""), str(r.b("ping_msg") or ""))
    return (200 if res.get("ok") else 400), res


# ---------------------------------------------------------------------------
# Clipboard & sharing
# ---------------------------------------------------------------------------
@route("GET", "/api/v1/clipboard", module="clipboard")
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
    return {"ok": True, "text": text, "item": item, "history": [{k: v for k, v in h.items() if k != "path"} for h in history]}


@route("GET", "/api/v1/clipboard/media", module="clipboard")
def clipboard_media(r: Request):
    found = desk.clipboard_media_file(r.q("id"))
    if not found:
        return 404, {"ok": False, "error": "Clipboard media no longer available"}
    path, mime, name = found
    r.h.send_bytes(200, path.read_bytes(), mime, {"Content-Disposition": qc.content_disposition("inline", name)})


@route("POST", "/api/v1/clipboard", module="clipboard")
def clipboard_set(r: Request):
    action = str(r.b("action") or "")
    if action in ("pin", "delete", "clear"):
        return {"ok": True, "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_action(action, str(r.b("id") or ""))]}
    if r.b("data_base64"):
        try:
            raw = base64.b64decode(str(r.b("data_base64")))
        except ValueError:
            return 400, {"ok": False, "error": "Invalid media payload"}
        res = desk.write_clipboard_media(raw, str(r.b("mime") or "application/octet-stream"), str(r.b("filename") or ""), source="phone")
        if not res.get("ok"):
            return 400, res
        if r.b("notify", False):
            qc.notify("Clipboard from phone", str(res["item"].get("filename") or "Image/File"))
        return {
            "ok": True,
            "item": {k: v for k, v in res["item"].items() if k != "path"},
            "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_history()],
        }
    text = str(r.b("text") or "")
    if not text:
        return 400, {"ok": False, "error": "Clipboard is empty"}
    desk.write_clipboard(text, source="phone")
    if r.b("notify", False) and text.strip():
        qc.notify("Clipboard from phone", text[:180])
    return {"ok": True, "text": text, "history": [{k: v for k, v in h.items() if k != "path"} for h in desk.clipboard_history()]}


@route("POST", "/api/v1/share", module="files")
def share(r: Request):
    result: dict = {"ok": True}
    open_after = bool(r.b("open_on_desktop", True))
    if r.b("data_base64"):
        dest = desk.save_incoming_file(str(r.b("filename") or ""), base64.b64decode(str(r.b("data_base64"))))
        result.update(saved_file=str(dest), filename=dest.name)
        qc.notify("File from phone", f"{dest.name} → ~/Downloads/HyprLink")
        if open_after:
            desk.xdg_open(str(dest))
    text = str(r.b("text") or "").strip()
    if text:
        desk.write_clipboard(text)
        url = next((w for w in text.split() if w.startswith(("https://", "http://"))), "")
        if open_after and url:
            desk.xdg_open(url)
            result["opened"] = url
        subject = str(r.b("subject") or "")
        qc.notify("Shared from phone" + (f": {subject}" if subject else ""), text[:220])
    return result


@route("GET", "/api/v1/push/file", module="files")
def push_file(r: Request):
    path = desk.pushed_file(r.q("id"))
    if not path:
        return 404, {"ok": False, "error": "File is no longer available"}
    r.h.send_file(path)


@route("POST", "/api/v1/phone/notification")
def phone_notification(r: Request):
    return desk.handle_phone_notification(r.body)


@route("GET", "/api/v1/phone/notifications")
def phone_notifications_list(r: Request):
    return {"ok": True, "notifications": desk.phone_notifications()}


@route("POST", "/api/v1/phone/scrcpy", module="scrcpy")
def phone_scrcpy(r: Request):
    return desk.launch_scrcpy(str(r.b("package") or ""), str(r.b("app_name") or ""))


@route("POST", "/api/v1/phone/reply")
def phone_reply(r: Request):
    return desk.queue_phone_reply(str(r.b("key") or ""), str(r.b("text") or ""))


@route("POST", "/api/v1/phone/action")
def phone_action(r: Request):
    try:
        idx = int(r.b("index", -1))
    except (TypeError, ValueError):
        idx = -1
    return desk.queue_phone_action(str(r.b("key") or ""), idx)


@route("POST", "/api/v1/phone/dismiss")
def phone_dismiss(r: Request):
    return desk.queue_phone_dismiss(str(r.b("key") or ""))


@route("GET", "/api/v1/phone/actions/wait")
def phone_actions_wait(r: Request):
    try:
        timeout = float(r.q("timeout", "25"))
    except ValueError:
        timeout = 25.0
    return {"ok": True, "commands": desk.wait_phone_commands(timeout)}


# ---------------------------------------------------------------------------
# Vault (2FA): pairing, terminal, files
# ---------------------------------------------------------------------------
@route("POST", "/api/v1/pair/request")
def pair_request(r: Request):
    try:
        req = sec.create_pair_request(str(r.b("name") or ""), str(r.b("public_key") or ""), r.ip)
    except (ValueError, TypeError) as exc:
        return 400, {"ok": False, "error": f"Invalid device key: {exc}"}
    sec.audit(r.ip, "PAIR_REQUESTED", str(r.b("name") or ""))
    desk.announce_pair_request(str(r.b("name") or "Smartphone"), req["code"], req["request_id"])
    return {"ok": True, **req}


@route("GET", "/api/v1/pair/status")
def pair_status(r: Request):
    return {"ok": True, **sec.pair_status(r.q("id")[:40])}


@route("POST", "/api/v1/vault/challenge")
def vault_challenge(r: Request):
    challenge = sec.new_challenge(str(r.b("device_id") or ""))
    if not challenge:
        return 401, {"ok": False, "device_unknown": True, "error": "This phone is not paired."}
    return {"ok": True, **challenge}


@route("POST", "/api/v1/shell/unlock")
def vault_unlock(r: Request):
    device_id = str(r.b("device_id") or "")
    ok = sec.verify_challenge(device_id, str(r.b("challenge_id") or ""), str(r.b("signature") or ""))
    if not ok:
        LIMITER.fail(r.ip)
        return 401, {
            "ok": False,
            "device_unknown": ok is None,
            "error": "This phone is not paired." if ok is None else "Signature invalid or expired.",
        }
    sec.audit(r.ip, "VAULT_UNLOCKED", f"device={device_id}")
    return {"ok": True, "shell_token": sec.create_shell_token(sec.load_config()), "expires_in": sec.SHELL_TOKEN_TTL}


@route("POST", "/api/v1/shell/lock")
def vault_lock(r: Request):
    sec.audit(r.ip, "VAULT_LOCKED")
    return {"ok": True, "locked": True}


@route("GET", "/api/v1/shell/state")
def shell_state(r: Request):
    return {"ok": True, "unlocked": r.h.vault_open({})}


def _term(r: Request):
    sess = term.get(str(r.b("id") or r.q("id")))
    return sess if sess and sess.alive else None


@route("POST", "/api/v1/term/open", vault=True, module="terminal")
def term_open(r: Request):
    existing = term.get(str(r.b("id") or ""))
    sess = term.open_session(int(r.b("cols") or 80), int(r.b("rows") or 24), str(r.b("id") or ""))
    if sess is not existing:
        sec.audit(r.ip, "TERMINAL_OPENED", sess.id)
    return {"ok": True, **sess.info()}


@route("GET", "/api/v1/term/stream", vault=True, module="terminal")
def term_stream(r: Request):
    sess = term.get(r.q("id"))
    if not sess:
        return 404, {"ok": False, "error": "Terminal closed."}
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
        while h.vault_open({}):
            data, offset = sess.read(offset, 15)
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


@route("POST", "/api/v1/term/input", vault=True, module="terminal")
def term_input(r: Request):
    sess = _term(r)
    if not sess:
        return 404, {"ok": False, "error": "Terminal closed."}
    sess.write(str(r.b("data") or ""))
    return {"ok": True}


@route("POST", "/api/v1/term/resize", vault=True, module="terminal")
def term_resize(r: Request):
    sess = _term(r)
    if not sess:
        return 404, {"ok": False, "error": "Terminal closed."}
    sess.resize(int(r.b("cols") or 80), int(r.b("rows") or 24))
    return {"ok": True}


@route("POST", "/api/v1/term/close", vault=True, module="terminal")
def term_close(r: Request):
    closed = term.close_session(str(r.b("id") or ""))
    if closed:
        sec.audit(r.ip, "TERMINAL_CLOSED", str(r.b("id")))
    return {"ok": True, "closed": closed}


@route("GET", "/api/v1/vault/devices", vault=True)
def vault_devices(r: Request):
    return {"ok": True, "devices": sec.list_devices()}


@route("POST", "/api/v1/vault/revoke")
def vault_revoke(r: Request):
    target = str(r.b("device_id") or "").strip()
    if not target:
        return 400, {"ok": False, "error": "device_id required"}
    removed = sec.revoke_devices(target)
    sec.audit(r.ip, "DEVICE_UNPAIRED", target)
    return {"ok": True, "removed": removed}


@route("GET", "/api/v1/files", vault=True, module="files")
def files(r: Request):
    return desk.list_directory(r.q("dir"))


@route("GET", "/api/v1/files/download", vault=True, module="files")
def file_download(r: Request):
    path = desk.safe_user_path(r.q("path"))
    if not path or not path.is_file():
        return 404, {"ok": False, "error": "File not found or blocked"}
    r.h.send_file(path)


@route("POST", "/api/v1/files/upload", vault=True, module="files")
def file_upload(r: Request):
    data = base64.b64decode(str(r.b("data_base64"))) if r.b("data_base64") else str(r.b("text") or "").encode()
    dest = desk.save_incoming_file(str(r.b("filename") or ""), data)
    qc.notify("File from phone", f"{dest.name} ({len(data):,} B) → ~/Downloads/HyprLink")
    if r.b("open_on_desktop") or r.b("open"):
        desk.xdg_open(str(dest))
    return {"ok": True, "filename": dest.name, "path": str(dest), "size": len(data)}


@route("POST", "/api/v1/files/open", vault=True, module="files")
def file_open(r: Request):
    target = str(r.b("path") or r.b("url") or "").strip()
    if not target.startswith(("https://", "http://")):
        path = desk.safe_user_path(target)
        if not path or not path.exists():
            return 403, {"ok": False, "error": "Only URLs or existing files inside ~ are allowed"}
        target = str(path)
    desk.xdg_open(target)
    return {"ok": True, "opened": target}


# ---------------------------------------------------------------------------
# HTTPS server & UDP LAN discovery
# ---------------------------------------------------------------------------
def _redirect_plain_http(sock: socket.socket) -> None:
    try:
        head = sock.recv(8192).decode("latin-1", errors="replace")
        parts = head.split(" ", 2)
        path = parts[1] if len(parts) > 2 and parts[1].startswith("/") else "/"
        host = next((ln.split(":", 1)[1].strip() for ln in head.split("\r\n") if ln.lower().startswith("host:")), "")
        if not host or not all(c.isalnum() or c in ".-:[]" for c in host):
            host = "localhost"
        if any(c in path for c in "\r\n "):
            path = "/"
        sock.sendall(f"HTTP/1.1 308 Permanent Redirect\r\nLocation: https://{host}{path}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
    except OSError:
        pass


class BridgeServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, ssl_ctx: ssl.SSLContext):
        super().__init__(address, Handler)
        self.ssl_ctx = ssl_ctx

    def finish_request(self, request, client_address) -> None:
        request.settimeout(30)
        try:
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if not first:
            return
        if first != b"\x16":
            _redirect_plain_http(request)
            return
        try:
            tls = self.ssl_ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            Handler(tls, client_address, self)
        except OSError:
            pass
        finally:
            try:
                tls.close()
            except OSError:
                pass


def is_running(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.8):
            return True
    except OSError:
        return False


def local_api_post(path: str, payload: dict, timeout: float = 3.0) -> dict | None:
    """Sends an authenticated POST to the live local daemon so in-memory queues wake immediately."""
    import urllib.request

    cfg = sec.load_config()
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    if not is_running(port):
        return None
    token = sec.create_session_token(cfg, ttl=300)
    req = urllib.request.Request(
        f"https://127.0.0.1:{port}{path}",
        data=desk.json_dumps(payload),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def lan_ips() -> list[str]:
    res = qc.run(["ip", "-4", "-br", "addr"])
    return [
        a.split("/")[0]
        for line in (res.stdout.splitlines() if res else [])
        if not line.startswith("lo ")
        for a in line.split()[2:]
        if "/" in a
    ]


def bridge_info() -> dict:
    cfg = sec.load_config()
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    ips = lan_ips()
    return {
        "ok": True,
        "version": VERSION,
        "enabled": bool(cfg.get("enabled", True)),
        "running": is_running(port),
        "port": port,
        "lan_ips": ips,
        "base_url": f"https://{ips[0] if ips else '127.0.0.1'}:{port}",
        "username": sec.CURRENT_USER,
        "hostname": socket.gethostname(),
        "cert_sha256": sec.ensure_tls()[2],
        "paired_devices": len(sec.list_devices()),
        "capabilities": config.capabilities(),
        "hyprland_mode": "lua" if qc.is_hyprland_lua() else "classic",
    }


def _serve_udp_discovery(https_port: int) -> None:
    disc_port = https_port + 1
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", disc_port))
    except OSError:
        return
    try:
        while True:
            try:
                data, addr = sock.recvfrom(512)
            except OSError:
                break
            if not data or not data.startswith(b"HYPRLINK_DISCOVER"):
                continue
            payload = {
                "service": SERVICE_ID,
                "app": APP_NAME,
                "version": VERSION,
                "hostname": socket.gethostname(),
                "username": sec.CURRENT_USER,
                "port": https_port,
                "cert_sha256": sec.ensure_tls()[2],
                "ips": lan_ips(),
                "capabilities": config.capabilities(),
            }
            try:
                sock.sendto(desk.json_dumps(payload), addr)
            except OSError:
                pass
    finally:
        sock.close()


def serve(*, port_override: int | None = None, host_override: str | None = None) -> None:
    cfg = sec.load_config()
    port = int(port_override if port_override is not None else cfg.get("port", sec.DEFAULT_PORT))
    host = host_override if host_override is not None else str(cfg.get("host", "0.0.0.0"))
    pid_file = qc.runtime_path("bridge.pid")
    pid_file.write_text(str(os.getpid()))
    desk.UINPUT.warm_up()

    def watch_clipboard() -> None:
        while True:
            try:
                desk.read_clipboard_item()
            except Exception:
                pass
            time.sleep(1.0)

    threading.Thread(target=watch_clipboard, daemon=True).start()
    threading.Thread(target=_serve_udp_discovery, args=(port,), daemon=True).start()
    tray_obj = None
    if config.tray_icon_enabled():
        from . import tray

        tray_obj = tray.start_tray_background()
    if sec.list_devices():
        desk.maybe_autoconnect_adb(trusted=True)
    server = BridgeServer((host, port), sec.tls_context())
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    try:
        server.serve_forever()
    finally:
        if tray_obj is not None:
            tray_obj.stop()
        server.server_close()
        pid_file.unlink(missing_ok=True)


def start_daemon(force: bool = False) -> dict:
    cfg = sec.load_config()
    if force and not cfg.get("enabled", True):
        cfg["enabled"] = True
        sec.save_config(cfg)
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    if cfg.get("enabled", True) and not is_running(port):
        pkg_root = str(PKG_DIR.parent)
        env = dict(os.environ)
        existing_pp = env.get("PYTHONPATH", "")
        if pkg_root not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
        subprocess.Popen(
            [sys.executable, "-m", "hyprlink_desktop", "--serve"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(40):
            if is_running(port):
                break
            time.sleep(0.15)
    return bridge_info()


def stop_daemon(disable: bool = False) -> dict:
    if disable:
        cfg = sec.load_config()
        cfg["enabled"] = False
        sec.save_config(cfg)
    try:
        os.kill(int((config.runtime_dir() / "bridge.pid").read_text().strip()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    for pattern in (r"[h]yprlink_desktop.*--serve", r"[h]yprlink.*serve", r"[m]obile-bridge\.py --serve"):
        subprocess.run(["pkill", "-f", pattern], capture_output=True)
    port = int(sec.load_config().get("port", sec.DEFAULT_PORT))
    for _ in range(30):
        if not is_running(port):
            break
        time.sleep(0.1)
    return bridge_info()
