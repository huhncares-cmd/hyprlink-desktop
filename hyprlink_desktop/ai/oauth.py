"""OpenAI OAuth (PKCE) authentication and ~/.codex/auth.json reuse.

This is the way of the Codex CLI. OpenAI does not offer it for other programs and can end it at any
time; the API key is the official one. The settings say so.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import http.server
import json
import logging
import os
import secrets
import stat
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import common as qc
from ..i18n import tr

logger = logging.getLogger(__name__)
_OPENER = urllib.request.build_opener(qc.NoRedirectHandler())

CODEX_AUTH_PATH = qc.HOME / ".codex" / "auth.json"
# Public OAuth 2.0 PKCE client ID (non-secret by RFC 7636; overridable via OPENAI_OAUTH_CLIENT_ID).
OPENAI_CLIENT_ID = os.environ.get("OPENAI_OAUTH_CLIENT_ID", "app_EMoamEEZ73f0CkXaXp7hrann")
OPENAI_AUTH_URL = "https://auth.openai.com/oauth/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
OPENAI_REDIRECT_PORT = 1455
OPENAI_REDIRECT_URI = f"http://localhost:{OPENAI_REDIRECT_PORT}/auth/callback"


def oauth_path() -> Path:
    return qc.data_path("openai-oauth.json")


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        parsed = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return parsed if isinstance(parsed, dict) else {}
    except (IndexError, ValueError, TypeError):
        return {}


def _read_safe_cred_json(path: Path, *, tighten_if_owned: bool = False) -> dict | None:
    """Opens a regular non-symlink credential file with O_NOFOLLOW + fstat and parses JSON."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            logger.warning("Ignoring credential file not owned by current user: %s", path)
            return None
        if (st.st_mode & 0o077) != 0:
            if tighten_if_owned:
                os.fchmod(fd, 0o600)
            else:
                logger.warning("Ignoring overly permissive external credential file (%o): %s", st.st_mode & 0o777, path)
                return None
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            data = json.loads(fh.read(2 * 1024 * 1024))
            return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _is_safe_cred_file(path: Path, *, tighten_if_owned: bool = False) -> bool:
    """Verifies a credential file is a regular non-symlink file owned by the current user with private mode."""
    try:
        if path.is_symlink():
            logger.warning("Ignoring symlinked credential file: %s", path)
            return False
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            logger.warning("Ignoring credential file not owned by current user: %s", path)
            return False
        if (st.st_mode & 0o077) != 0:
            if tighten_if_owned:
                os.chmod(path, 0o600)
            else:
                logger.warning("Ignoring overly permissive external credential file (%o): %s", st.st_mode & 0o777, path)
                return False
        return True
    except OSError:
        return False


def get_oauth_status() -> dict:
    for path, own_file in ((oauth_path(), True), (CODEX_AUTH_PATH, False)):
        if not path.exists():
            continue
        data = _read_safe_cred_json(path, tighten_if_owned=own_file)
        if not isinstance(data, dict):
            continue
        tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else data
        access, api_key = tokens.get("access_token"), data.get("OPENAI_API_KEY") or tokens.get("api_key")
        if not (access or api_key):
            continue
        claims = _jwt_claims(access) if isinstance(access, str) and access else {}
        auth = claims.get("https://api.openai.com/auth")
        if not isinstance(auth, dict):
            auth = {}
        prof = claims.get("https://api.openai.com/profile")
        if not isinstance(prof, dict):
            prof = {}
        return {
            "connected": True,
            "source": str(path),
            "email": claims.get("email") or prof.get("email") or "OpenAI",
            "plan": auth.get("chatgpt_plan_type", ""),
            "account_id": tokens.get("account_id") or auth.get("chatgpt_account_id", ""),
            "access_token": access,
            # Every refresh token works once. Using that of the Codex CLI would sign it out.
            "refresh_token": tokens.get("refresh_token") if own_file else None,
            "borrowed": not own_file,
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
    with _OPENER.open(req, timeout=20) as resp:
        data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}


def refresh_oauth_token(refresh_token: str) -> str | None:
    if not refresh_token:
        return None
    try:
        tokens = _token_request({"grant_type": "refresh_token", "client_id": OPENAI_CLIENT_ID, "refresh_token": refresh_token})
    except Exception as exc:
        logger.debug("OpenAI OAuth token refresh failed: %s", exc)
        return None
    if not tokens.get("access_token"):
        return None
    if not tokens.get("refresh_token"):
        tokens["refresh_token"] = refresh_token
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
    result = {"ok": False, "error": tr("The sign-in was cancelled or took too long")}
    handled_callback = {"done": False}

    class Callback(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5.0)
            super().setup()

        def log_message(self, *_):
            pass

        def _send_html(self, code: int, message: str) -> None:
            safe_msg = html.escape(message)
            body = (
                "<!DOCTYPE html><meta charset=utf-8>"
                f"<body style='font:16px sans-serif;background:#111318;color:#e8eaf0;display:grid;place-items:center;height:90vh'>{safe_msg}</body>"
            ).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/auth/callback":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            got_state = (qs.get("state") or [""])[0]
            if not got_state or not hmac.compare_digest(got_state, state):
                # Do NOT abort the pending login flow on stray/CSRF requests with bad state
                self._send_html(400, tr("This sign-in link is not valid"))
                return
            handled_callback["done"] = True
            if not qs.get("code"):
                result["error"] = (qs.get("error_description") or qs.get("error") or [tr("Sign-in failed")])[0]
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
                    if not isinstance(tokens, dict) or not tokens.get("access_token"):
                        raise ValueError("Token endpoint did not return an access_token")
                    qc.write_json(oauth_path(), {"tokens": tokens, "saved_at": time.time()}, indent=2)
                    result.update(ok=True, error="")
                except Exception as exc:
                    result["error"] = str(exc)
            msg = tr("Signed in. You can close this tab.") if result["ok"] else tr("Sign-in failed: {error}", error=result["error"])
            self._send_html(200 if result["ok"] else 400, msg)

    try:
        server = http.server.HTTPServer(("127.0.0.1", OPENAI_REDIRECT_PORT), Callback)
        subprocess.Popen(["xdg-open", auth_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=qc.wayland_env())
        deadline = time.monotonic() + 120.0
        while not handled_callback["done"]:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            server.timeout = min(5.0, rem)
            server.handle_request()
        server.server_close()
    except OSError as exc:
        result["error"] = str(exc)
    return result
