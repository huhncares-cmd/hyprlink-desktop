"""Authenticated HTTPS/JSON API server, UDP LAN discovery, and daemon lifecycle for HyprLink."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import http.client
import http.server
import ipaddress
import json
import logging
import math
import os
import re
import signal
import socket
import socketserver
import ssl
import stat
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from pathlib import Path
from typing import Callable

from . import common as qc
from . import config
from . import desktop as desk
from . import events
from . import i18n
from .i18n import tr, tr_pc
from . import policy as pol
from . import restart
from . import routes as _routes
from . import security as sec
from . import terminal as term
from . import updates
from .routes import LIMITER, PKG_DIR, ROUTES, Request, lan_ips, run_agent
from .version import APP_NAME, AUTH_PROTOCOL, SERVICE_ID, VERSION

logger = logging.getLogger(__name__)
MAX_BODY = 48 * 1024 * 1024
MAX_JSON_BODY = 512 * 1024
MAX_PUBLIC_BODY = 64 * 1024
MAX_CONCURRENT_CONNS = 64
MAX_CONNS_PER_IP = 16
# Hosts that have not signed in lately share fewer slots than there are, so a handful of LAN
# hosts can never lock out a paired phone (or the local desktop, which is not counted here).
MAX_UNKNOWN_CONNS = 32
KNOWN_HOST_TTL = 24 * 3600.0
MAX_KNOWN_HOSTS = 64
# Unauthenticated sockets (first byte + TLS handshake) get a short budget, so a few LAN hosts
# holding half-open connections cannot exhaust MAX_CONCURRENT_CONNS for the paired phone.
HANDSHAKE_TIMEOUT = 10.0
_SAFE_HOST_RE = re.compile(r"^(?:[A-Za-z0-9.-]{1,253}|\[[0-9a-fA-F:]+\])(?::\d{1,5})?$")

# Register all HTTP endpoints at module import time and verify every route has a RoutePolicy
_routes.register_all()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HyprLink"
    sys_version = ""
    timeout = 60
    _headers_sent = False
    _unread = 0  # bytes of a raw body that the route has not read yet

    def log_message(self, *_args) -> None:
        pass

    def setup(self) -> None:
        super().setup()
        # The first request line must follow the handshake quickly; parse_request() then
        # restores the regular timeout for bodies, streams and keep-alive reuse.
        self.connection.settimeout(HANDSHAKE_TIMEOUT)

    def parse_request(self) -> bool:
        self.connection.settimeout(self.timeout)
        return super().parse_request()

    def end_headers(self) -> None:
        self._headers_sent = True
        super().end_headers()

    def send_header(self, keyword: str, value: str) -> None:
        k = str(keyword).replace("\r", "").replace("\n", "")
        v = str(value).replace("\r", "").replace("\n", "")
        super().send_header(k, v)

    def send_bytes(self, code: int, data: bytes, ctype: str, headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def _reject_before_body(self, code: int, payload: dict) -> None:
        """Rejects a request before reading large bodies while draining tiny ones (<=4 KiB) to avoid TCP RST."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if 0 < length <= 4096:
            try:
                self.rfile.read(length)
            except OSError:
                pass
        else:
            self.close_connection = True
        self.send_json(code, payload)

    def send_json(self, code: int, payload: dict) -> None:
        self.send_bytes(code, desk.json_dumps(payload), "application/json; charset=utf-8")

    def _wanted_part(self, size: int, etag: str) -> int:
        """First byte to send: apps continue a broken download with "Range: bytes=123-"."""
        wanted = re.fullmatch(r"bytes=(\d{1,18})-", (self.headers.get("Range") or "").strip())
        if not wanted or (self.headers.get("If-Range") or etag).strip() != etag:
            return 0
        start = int(wanted[1])
        return start if start < size else 0

    def send_file(self, path: Path) -> bool:
        """True when the file was sent to its end."""
        # O_NONBLOCK: opening a FIFO must not park the handler thread waiting for a writer.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(path, flags)
        except OSError:
            self.send_json(404, {"ok": False, "error": tr("This file is no longer available")})
            return False
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                # FIFOs, sockets and device nodes are never served (hang / endless stream / info leak).
                self.send_json(404, {"ok": False, "error": tr("This file is no longer available")})
                return False
            os.set_blocking(fd, True)
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
            start = self._wanted_part(st.st_size, etag)
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{st.st_size - 1}/{st.st_size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", etag)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(st.st_size - start))
            self.send_header("Content-Disposition", qc.content_disposition("attachment", path.name))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                fh.seek(start)
                left = st.st_size - start
                # A log that keeps growing must not send more than was announced.
                while left and (chunk := fh.read(min(left, 256 * 1024))):
                    self.wfile.write(chunk)
                    left -= len(chunk)
            if left:  # it got shorter: the other side waits for bytes that never come
                self.close_connection = True
            return not left
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _read_body(self, limit: int = MAX_BODY) -> dict | None:
        if (self.headers.get("Transfer-Encoding") or "").strip():
            self.close_connection = True
            self.send_json(501, {"ok": False, "error": "Transfer-Encoding is not supported; provide Content-Length."})
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            self.close_connection = True
            self.send_json(413, {"ok": False, "error": tr("This is too large to send")})
            return None
        if length == 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):  # not JSON, or thousands of brackets
            data = {}
        return data if isinstance(data, dict) else {}

    def body_chunks(self):
        """The body of a raw_body route, piece by piece."""
        while self._unread:
            try:
                chunk = self.rfile.read1(min(self._unread, 256 * 1024))
            except OSError as exc:  # not to be mixed up with a problem of the disk
                raise ConnectionAbortedError("upload interrupted") from exc
            if not chunk:
                raise ConnectionAbortedError("upload interrupted")
            self._unread -= len(chunk)
            yield chunk

    def _raw_body_length(self) -> int | None:
        length = self.headers.get("Content-Length") or ""
        if (self.headers.get("Transfer-Encoding") or "").strip() or not re.fullmatch(r"\d{1,18}", length.strip()):
            self.close_connection = True
            self.send_json(411, {"ok": False, "error": "Content-Length is required."})
            return None
        return int(length)

    def _dispatch(self, method: str) -> None:
        self._headers_sent = False
        self._unread = 0
        i18n.use_request(self.headers.get("Accept-Language"))
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        entry = ROUTES.get((method, parsed.path))
        if not entry:
            self._reject_before_body(404, {"ok": False, "error": f"Unknown endpoint: {parsed.path}"})
            return
        fn, route_policy = entry
        if not isinstance(route_policy, pol.RoutePolicy):
            self._reject_before_body(403, {"ok": False, "error": "Unclassified endpoint denied."})
            return
        ip = self.client_address[0]

        if route_policy.access == "public":
            auth = pol.AuthContext(authenticated=False)
        else:
            auth, err = pol.authenticate_request(self.headers, ip, limiter=LIMITER)
            if err is not None or auth is None:
                code, payload = err if err else (401, {"ok": False, "error": "Unauthorized."})
                self._reject_before_body(code, payload)
                return
            if not auth.is_local:
                self.server.note_authenticated(self.client_address)

        # Pre-check module disabled before reading large bodies
        if route_policy.module and not config.module_enabled(route_policy.module):
            self._reject_before_body(
                403,
                {
                    "ok": False,
                    "feature_disabled": True,
                    "module": route_policy.module,
                    "error": tr("{name} is turned off in HyprLink on the PC", name=tr(config.MODULE_NAMES.get(route_policy.module, route_policy.module))),
                },
            )
            return

        # Pre-check Vault header before reading large POST uploads (when token is in header or body is large)
        if route_policy.access != "public" and pol.requires_vault(route_policy):
            try:
                declared_len = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                declared_len = 0
            has_small_body_token_possible = (
                method == "POST"
                and not pol.extract_vault_token(self.headers)
                and 0 < declared_len <= 4096
            )
            if not has_small_body_token_possible:
                deny = pol.check_module_and_vault(auth, route_policy, self.headers)
                if deny is not None:
                    self._reject_before_body(deny[0], deny[1])
                    return

        if route_policy.max_body is not None:
            body_limit = int(route_policy.max_body)
        elif route_policy.access == "public":
            body_limit = MAX_PUBLIC_BODY
        else:
            body_limit = MAX_JSON_BODY
        if route_policy.raw_body:
            length = self._raw_body_length()
            if length is None:
                return
            self._unread, body = length, {}
        else:
            body = self._read_body(limit=body_limit) if method == "POST" else {}
        if body is None:
            return

        if route_policy.access != "public":
            deny = pol.check_module_and_vault(auth, route_policy, self.headers, body)
            if deny is not None:
                self.close_connection = self.close_connection or bool(self._unread)
                self.send_json(deny[0], deny[1])
                return

        try:
            with _working(parsed.path):
                result = fn(Request(self, query, body, auth, route_policy))
        except ConnectionError:
            self.close_connection = True
            return
        except Exception as exc:
            _log_route_error(method, parsed.path, exc)
            if not self._headers_sent:
                self.send_json(500, {"ok": False, "error": tr("Something went wrong on the PC")})
            else:
                self.close_connection = True
            return
        if self._unread:
            self.close_connection = True  # the rest of the body would look like the next request
        if result is not None:
            code, payload = result if isinstance(result, tuple) else (200, result)
            self.send_json(code, payload)


_LOGGED: dict[tuple, float] = {}


def _log_route_error(method: str, path: str, exc: Exception) -> None:
    """With the place in the code, but the same error only every ten minutes: the app may ask once a second."""
    last = traceback.extract_tb(exc.__traceback__)[-1]
    key, now = (method, path, type(exc), last.filename, last.lineno), time.monotonic()
    if now - _LOGGED.get(key, -math.inf) < 600:
        return
    _LOGGED[key] = now
    logger.error("%s %s failed", method, path, exc_info=exc)


_WORKING = 0
_WORKING_LOCK = threading.Lock()


@contextlib.contextmanager
def _working(path: str):
    """Counts requests that a restart would break off. Long polls only wait."""
    global _WORKING
    counts = not path.endswith("/wait")
    if counts:
        with _WORKING_LOCK:
            _WORKING += 1
    try:
        yield
    finally:
        if counts:
            with _WORKING_LOCK:
                _WORKING -= 1


def _in_use() -> bool:
    return _WORKING > 0 or term.in_use() or _routes.chat_busy()


def _allowed_redirect_hosts(sock: socket.socket) -> tuple[set[str], str]:
    allowed: set[str] = {"localhost", "127.0.0.1", "::1"}
    sock_ip, sock_port = "localhost", sec.DEFAULT_PORT
    try:
        sock_name = sock.getsockname()
        if isinstance(sock_name, tuple) and len(sock_name) >= 2:
            sock_ip, sock_port = str(sock_name[0]), int(sock_name[1])
    except (OSError, ValueError, TypeError):
        pass
    if sock_ip and sock_ip not in ("0.0.0.0", "::"):
        allowed.add(sock_ip)
    bind_host = config.bind_host()
    if bind_host and bind_host not in ("0.0.0.0", "::", "*"):
        allowed.add(bind_host)
    for ip in lan_ips():
        allowed.add(ip)
    fallback_host = f"[{sock_ip}]" if ":" in sock_ip else (sock_ip if sock_ip not in ("", "0.0.0.0", "::") else "localhost")
    fallback = f"{fallback_host}:{sock_port}" if sock_port and sock_port != 443 else fallback_host
    return allowed, fallback


def _redirect_plain_http(sock: socket.socket) -> None:
    try:
        head = sock.recv(8192).decode("latin-1", errors="replace")
        parts = head.split(" ", 2)
        path = parts[1] if len(parts) > 2 and parts[1].startswith("/") else "/"
        if path.startswith("//") or "\\" in path or any(c in path for c in "\r\n "):
            path = "/"
        raw_host = next((ln.split(":", 1)[1].strip() for ln in head.split("\r\n") if ln.lower().startswith("host:")), "")
        allowed_hosts, fallback = _allowed_redirect_hosts(sock)
        host = fallback
        if raw_host and _SAFE_HOST_RE.fullmatch(raw_host) and ".." not in raw_host:
            try:
                parsed_host = urllib.parse.urlparse(f"https://{raw_host}")
                hostname = (parsed_host.hostname or "").lower()
                port_num = parsed_host.port
            except ValueError:
                hostname, port_num = "", None
            if hostname in allowed_hosts and (port_num is None or 1 <= port_num <= 65535):
                host = raw_host
        sock.sendall(
            f"HTTP/1.1 308 Permanent Redirect\r\nLocation: https://{host}{path}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
        )
    except (OSError, ValueError):
        pass


class BridgeServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, ssl_ctx: ssl.SSLContext):
        host = str(address[0]) if address else ""
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)
        self.ssl_ctx = ssl_ctx
        self._conn_sem = threading.BoundedSemaphore(MAX_CONCURRENT_CONNS)
        self._ip_lock = threading.Lock()
        self._ip_counts: dict[str, int] = {}
        self._known_hosts: dict[str, float] = {}
        self._unknown_conns: dict[tuple, socket.socket | None] = {}  # oldest first

    def _make_room_locked(self, ip: str) -> bool:
        """All places for unknown hosts are taken: whoever has the most gives up the oldest one. So a
        phone that wants to pair gets in, however many addresses somebody else fills them from."""
        taken = collections.Counter(str(a[0]) for a in self._unknown_conns)
        most = max(taken.values())
        if taken[ip] >= most > 1:
            return False
        victim = next(a for a in self._unknown_conns if taken[str(a[0])] == most)
        sock = self._unknown_conns.pop(victim)
        try:
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)  # its thread wakes up and cleans up
        except OSError:
            pass
        return True

    def _admit_locked(self, address: tuple, sock: socket.socket | None = None) -> bool:
        ip = str(address[0])
        if self._ip_counts.get(ip, 0) >= MAX_CONNS_PER_IP:
            return False
        if time.monotonic() - self._known_hosts.get(ip, float("-inf")) > KNOWN_HOST_TTL:
            if len(self._unknown_conns) >= MAX_UNKNOWN_CONNS and not self._make_room_locked(ip):
                return False
            self._unknown_conns[address] = sock
        self._ip_counts[ip] = self._ip_counts.get(ip, 0) + 1
        return True

    def note_authenticated(self, address: tuple) -> None:
        """A paired phone signed in from this address: it no longer competes with unknown hosts."""
        with self._ip_lock:
            self._unknown_conns.pop(address, None)
            self._known_hosts.pop(str(address[0]), None)
            self._known_hosts[str(address[0])] = time.monotonic()
            while len(self._known_hosts) > MAX_KNOWN_HOSTS:
                self._known_hosts.pop(next(iter(self._known_hosts)))

    def finish_request(self, request, client_address) -> None:
        ip = str(client_address[0]) if client_address else ""
        is_loopback = _is_loopback_host(ip)
        if not self._conn_sem.acquire(blocking=False):
            return
        if ip and not is_loopback:
            with self._ip_lock:
                admitted = self._admit_locked(client_address, request)
            if not admitted:
                self._conn_sem.release()
                return
        try:
            request.settimeout(HANDSHAKE_TIMEOUT)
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
                tls = self.ssl_ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
            except (ssl.SSLError, OSError):
                return
            with self._ip_lock:
                if client_address in self._unknown_conns:
                    self._unknown_conns[client_address] = tls  # `request` is only a shell from here on
            try:
                tls.do_handshake()
                Handler(tls, client_address, self)
            except OSError:
                pass
            finally:
                try:
                    tls.close()
                except OSError:
                    pass
        finally:
            if ip and not is_loopback:
                with self._ip_lock:
                    self._unknown_conns.pop(client_address, None)
                    rem = self._ip_counts.get(ip, 1) - 1
                    if rem <= 0:
                        self._ip_counts.pop(ip, None)
                    else:
                        self._ip_counts[ip] = rem
            self._conn_sem.release()


def _local_connect_host(cfg: dict | None = None) -> str:
    host = str((cfg or sec.load_config()).get("host") or "0.0.0.0").strip()
    return "127.0.0.1" if host in ("", "0.0.0.0", "::", "*") else host


def is_running(port: int, host: str = "") -> bool:
    target = host or _local_connect_host()
    try:
        with socket.create_connection((target, port), timeout=0.8):
            return True
    except OSError:
        return False


def local_api_post(path: str, payload: dict, timeout: float = 3.0) -> dict | None:
    """Sends a pinned-TLS, loopback-authenticated POST to the live local daemon."""
    cfg = sec.load_config()
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    host = _local_connect_host(cfg)
    if not is_running(port, host):
        return None
    expected_fp = sec.ensure_tls()[2].replace(":", "").lower()
    token = sec.create_local_token(ttl=60)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
    try:
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True) if conn.sock else None
        if not der:
            return None
        actual_fp = hashlib.sha256(der).hexdigest().lower()
        if actual_fp != expected_fp:
            logger.warning("local_api_post rejected mismatched TLS certificate fingerprint")
            return None
        conn.request(
            "POST",
            path,
            body=desk.json_dumps(payload),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def bridge_info() -> dict:
    cfg = sec.load_config()
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    host = str(cfg.get("host") or "0.0.0.0").strip() or "0.0.0.0"
    ips = lan_ips()
    display_ip = (ips[0] if ips else "127.0.0.1") if host in ("0.0.0.0", "::", "*") else host
    return {
        "ok": True,
        "version": VERSION,
        "auth_protocol": AUTH_PROTOCOL,
        "enabled": bool(cfg.get("enabled", True)),
        "running": is_running(port, _local_connect_host(cfg)),
        "host": host,
        "port": port,
        "lan_ips": ips,
        "base_url": f"https://{display_ip}:{port}",
        "username": sec.CURRENT_USER,
        "hostname": socket.gethostname(),
        "cert_sha256": sec.ensure_tls()[2],
        "paired_devices": len(sec.list_devices()),
        "capabilities": config.capabilities(),
        "hyprland_mode": "lua" if qc.is_hyprland_lua() else "classic",
    }


def _is_loopback_host(host: str) -> bool:
    clean = (host or "").strip()
    if clean in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def _serve_udp_discovery(https_port: int, bind_host: str = "0.0.0.0") -> None:
    if _is_loopback_host(bind_host):
        return
    disc_port = https_port + 1
    udp_host = "0.0.0.0" if bind_host in ("", "0.0.0.0", "::", "*") else bind_host
    if ":" in udp_host:
        # IPv4 UDP broadcast discovery does not apply to dedicated IPv6 bind addresses
        return
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((udp_host, disc_port))
    except OSError:
        return
    recent_ips: dict[str, float] = {}
    own_ips: tuple[float, list[str]] = (float("-inf"), [])  # asking for them starts a program
    try:
        while True:
            try:
                data, addr = sock.recvfrom(512)
            except OSError:
                break
            if not data or not data.startswith(b"HYPRLINK_DISCOVER"):
                continue
            if not config.discovery_enabled():
                continue
            now = time.monotonic()
            src_ip = str(addr[0]) if addr else ""
            if src_ip and now - recent_ips.get(src_ip, 0.0) < 0.5:
                continue
            if len(recent_ips) >= 256:
                recent_ips = {k: v for k, v in recent_ips.items() if now - v < 5.0}
            if src_ip:
                recent_ips[src_ip] = now
            if now - own_ips[0] > 10:
                own_ips = (now, [udp_host] if udp_host != "0.0.0.0" else lan_ips())
            # Minimal LAN discovery payload (no username or capability dump)
            payload = {
                "service": SERVICE_ID,
                "app": APP_NAME,
                "version": VERSION,
                "auth_protocol": AUTH_PROTOCOL,
                "hostname": socket.gethostname(),
                "port": https_port,
                "cert_sha256": sec.ensure_tls()[2],
                "ips": own_ips[1],
            }
            try:
                sock.sendto(desk.json_dumps(payload), addr)
            except OSError:
                pass
    finally:
        sock.close()


def _clipboard_watch_tick() -> bool:
    """One clipboard watcher poll; returns True when the desktop clipboard was read.

    The clipboard is only read (and recorded into clipboard.json / clip-media/) while the
    clipboard module is enabled, so disabling it stops all local clipboard persistence.
    """
    try:
        if not config.module_enabled("clipboard"):
            return False
        desk.read_clipboard_item()
        return True
    except Exception as exc:
        logger.debug("Clipboard watcher poll failed: %s", exc)
        return False


def warn_outdated_phones() -> None:
    """Every start says so if a paired phone has an app this version does not work with any more."""
    names = {d["device_id"]: d["name"] for d in sec.list_devices()}
    for warning in updates.app_compat_warnings(desk.phone_app_versions(), names):
        qc.notify(
            tr_pc("The app on {name} is outdated", name=warning["name"]),
            tr_pc("Version {version} is installed, this PC requires {min} or newer.", version=warning["app_version"], min=warning["min_app_version"]),
        )


def _report_damaged_config(path: Path, locked: bool) -> None:
    logger.warning("Settings file cannot be read: %s (%s)", path, "everything locked" if locked else "last readable state in use")
    body = tr_pc("{file} is damaged. Nothing can be used from the phone until it is repaired or deleted.", file=path.name) if locked \
        else tr_pc("{file} is damaged. Your last working settings stay active.", file=path.name)
    qc.notify(tr_pc("HyprLink can't read its settings"), body)


def serve(*, port_override: int | None = None, host_override: str | None = None) -> None:
    config.on_damaged = _report_damaged_config
    cfg = sec.load_config()
    if not cfg.get("enabled", True) and os.environ.get("SYSTEMD_EXEC_PID") == str(os.getpid()):
        logger.warning("HyprLink is switched off. Switch it on in the app or with: hyprlink start")
        return
    port = int(port_override if port_override is not None else cfg.get("port", sec.DEFAULT_PORT))
    host = host_override if host_override is not None else str(cfg.get("host", "0.0.0.0"))
    pid_file = qc.runtime_path("bridge.pid")
    pid_file.write_text(str(os.getpid()))
    desk.UINPUT.warm_up()

    def watch_clipboard() -> None:
        with events.CLIPBOARD.needed():
            while True:
                seen = events.CLIPBOARD_CHANGES.count
                _clipboard_watch_tick()
                if events.CLIPBOARD.alive:
                    # Once a minute anyway: the module may have been switched on in the meantime.
                    events.CLIPBOARD_CHANGES.wait(seen, 60.0)
                    time.sleep(0.1)
                else:
                    time.sleep(1.0)

    threading.Thread(target=watch_clipboard, daemon=True).start()
    threading.Thread(target=_serve_udp_discovery, args=(port, host), daemon=True).start()
    warn_outdated_phones()
    tray_obj = None
    if config.tray_icon_enabled():
        try:
            from .tray import start_tray_background

            tray_obj = start_tray_background()
        except Exception as exc:
            logger.debug("Tray startup skipped: %s", exc)
            tray_obj = None

    server = BridgeServer((host, port), sec.tls_context())

    again = threading.Event()

    def stop(*_args):
        threading.Thread(target=server.shutdown, daemon=True).start()

    def start_again() -> None:
        again.set()
        stop()

    global restart_here
    restart_here = start_again

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    restart.UpdateWatch(_in_use, start_again).start()
    try:
        server.serve_forever()
    finally:
        term.close_all()
        events.stop_all()  # start_again() keeps the process
        if tray_obj is not None:
            try:
                tray_obj.stop()
            except Exception as exc:
                logger.debug("Tray shutdown failed: %s", exc)
        server.server_close()
        pid_file.unlink(missing_ok=True)
    if again.is_set():
        restart.start_again()


_UNIT = "hyprlink.service"
#: Set while the service runs in this process, for the tray menu.
restart_here: Callable[[], None] | None = None


def _start_unit() -> bool:
    """Lets systemd start the service if its unit is switched on: it starts it again after a crash."""
    if any(os.environ.get(name) for name in ("HYPRLINK_CONFIG", "HYPRLINK_DATA_DIR", "HYPRLINK_RUNTIME_DIR")):
        return False  # The unit does not know about these.
    enabled = qc.run(["systemctl", "--user", "is-enabled", _UNIT])
    if not enabled or enabled.returncode != 0:
        return False
    qc.run(["systemctl", "--user", "reset-failed", _UNIT])
    started = qc.run(["systemctl", "--user", "start", _UNIT], timeout=15)
    return bool(started and started.returncode == 0)


def start_daemon(force: bool = False) -> dict:
    cfg = sec.load_config()
    if force and not cfg.get("enabled", True):
        cfg["enabled"] = True
        sec.save_config(cfg)
    port = int(cfg.get("port", sec.DEFAULT_PORT))
    host = _local_connect_host(cfg)
    if cfg.get("enabled", True) and not is_running(port, host):
        if not _start_unit():
            _spawn_daemon()
        for _ in range(30):
            if is_running(port, host):
                break
            time.sleep(0.1)
    return bridge_info()


def _spawn_daemon() -> None:
    env = qc.wayland_env()
    pkg_root = str(PKG_DIR.parent)
    existing_pp = env.get("PYTHONPATH", "")
    if pkg_root not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
    with qc.runtime_path("bridge.log").open("ab") as log:
        subprocess.Popen(
            [sys.executable, "-m", "hyprlink_desktop", "--serve"],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )


def is_bridge_process(pid: int) -> bool:
    """True only for a live HyprLink bridge daemon (`--serve` / `serve`) owned by this user.

    The PID file can outlive its daemon (crash, SIGKILL), and PIDs are recycled: without this
    check `stop` could SIGTERM whatever unrelated process inherited the number.
    """
    if pid <= 1 or pid == os.getpid():
        return False
    proc = Path(f"/proc/{pid}")
    try:
        if proc.stat().st_uid != os.getuid():
            return False
        argv = [a.decode("utf-8", "replace") for a in (proc / "cmdline").read_bytes().split(b"\0") if a]
    except OSError:
        return False
    serves = "--serve" in argv or "serve" in argv
    is_hyprlink = any(
        a == "hyprlink_desktop" or os.path.basename(a) in ("hyprlink", "hyprlink_desktop") for a in argv
    )
    return serves and is_hyprlink


def _signal_bridge(pid: int, sig: int) -> bool:
    """Signals `pid` only if it is the bridge; a pidfd pins the checked process against PID reuse."""
    try:
        pidfd = os.pidfd_open(pid) if hasattr(os, "pidfd_open") else -1
    except OSError:
        return False
    try:
        if not is_bridge_process(pid):
            return False
        if pidfd >= 0:
            signal.pidfd_send_signal(pidfd, sig)
        else:
            os.kill(pid, sig)
        return True
    except OSError:
        return False
    finally:
        if pidfd >= 0:
            os.close(pidfd)


def stop_daemon(disable: bool = True) -> dict:
    cfg = sec.load_config()
    if disable:
        cfg["enabled"] = False
        sec.save_config(cfg)
    pid_file = qc.runtime_path("bridge.pid")
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        pid = 0
    if pid and _signal_bridge(pid, signal.SIGTERM):
        for _ in range(20):
            if not is_running(int(cfg.get("port", sec.DEFAULT_PORT)), _local_connect_host(cfg)):
                break
            time.sleep(0.1)
    pid_file.unlink(missing_ok=True)
    return bridge_info()


__all__ = [
    "BridgeServer",
    "Handler",
    "LIMITER",
    "MAX_BODY",
    "MAX_PUBLIC_BODY",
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
