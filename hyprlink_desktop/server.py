"""Authenticated HTTPS/JSON API server, UDP LAN discovery, and daemon lifecycle for HyprLink."""

from __future__ import annotations

import base64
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
from . import routes as _routes
from . import security as sec
from .routes import LIMITER, PKG_DIR, ROUTES, Request, lan_ips, run_agent
from .version import APP_NAME, SERVICE_ID, VERSION

MAX_BODY = 48 * 1024 * 1024

# Register all HTTP endpoints at module import time
_routes.register_all()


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
        sock.sendall(
            f"HTTP/1.1 308 Permanent Redirect\r\nLocation: https://{host}{path}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
        )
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


__all__ = [
    "BridgeServer",
    "Handler",
    "LIMITER",
    "MAX_BODY",
    "ROUTES",
    "bridge_info",
    "is_running",
    "lan_ips",
    "local_api_post",
    "run_agent",
    "serve",
    "start_daemon",
    "stop_daemon",
]
