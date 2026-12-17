"""Opt-out update check against the hyprlink-desktop release tags on GitHub.

Privacy and safety:
- At most one check per 24 h (shared cache, cross-process lock); offline stays silent.
- Every check is two plain HTTPS GETs (GitHub tags API, then version.py of the newest tag on
  raw.githubusercontent.com) with certificate verification, no redirects, a size cap and a
  generic User-Agent. No identifiers or local data are sent. Settings can turn it off.
- Nothing is downloaded or installed. The fetched version.py is parsed with `ast` for three
  literal constants and never executed; links are built from the validated tag only.

An update that changes AUTH_PROTOCOL or raises MIN_APP_VERSION needs desktop and app updated
together: it is "important", cannot be ignored, only postponed.
"""

from __future__ import annotations

import ast
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import common as qc
from . import config
from .version import AUTH_PROTOCOL, MIN_APP_VERSION, VERSION

REPO = "huhncares-cmd/hyprlink-desktop"
TAGS_URL = f"https://api.github.com/repos/{REPO}/tags?per_page=100"
VERSION_FILE_URL = "https://raw.githubusercontent.com/" + REPO + "/{tag}/hyprlink_desktop/version.py"
CHECK_INTERVAL = 24 * 3600
RETRY_AFTER_ERROR = 3 * 3600
SNOOZE_SECONDS = 24 * 3600
MAX_RESPONSE_BYTES = 256 * 1024
TIMEOUT = 8.0
_TAG_RE = re.compile(r"^v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
_VERSION_RE = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
_CHECK_LOCK = threading.Lock()


def parse_version(raw: str) -> tuple[int, int, int] | None:
    m = _VERSION_RE.match(str(raw or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def newer(a: str, b: str) -> bool:
    """True if version `a` is strictly newer than `b` (unparsable versions are never newer)."""
    va, vb = parse_version(a), parse_version(b)
    return bool(va and vb and va > vb)


def enabled() -> bool:
    return bool(config.load_user_config().get("update_check", True))


def set_enabled(value: bool) -> bool:
    config.save_user_config({"update_check": bool(value)})
    return bool(value)


def _cache_path() -> Path:
    return config.data_dir() / "update-check.json"


def _load_cache() -> dict:
    data = qc.read_json(_cache_path(), {})
    return data if isinstance(data, dict) else {}


def _save_cache(data: dict) -> None:
    qc.private_dir(config.data_dir())
    qc.write_json(_cache_path(), data, indent=2)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - urllib hook
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("update check only talks HTTPS")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"hyprlink-desktop/{VERSION}", "Accept": "application/vnd.github+json"},
    )
    with _OPENER.open(req, timeout=TIMEOUT) as resp:
        if resp.status != 200:
            raise urllib.error.HTTPError(url, resp.status, "unexpected status", resp.headers, None)
        data = resp.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("response too large")
    return data


def latest_stable_tag(tags_json: bytes) -> str:
    """Highest `vX.Y.Z` tag; release candidates and anything else are ignored."""
    tags = json.loads(tags_json.decode("utf-8"))
    best, best_v = "", None
    for entry in tags if isinstance(tags, list) else []:
        name = str(entry.get("name") or "") if isinstance(entry, dict) else ""
        m = _TAG_RE.match(name)
        if not m:
            continue
        v = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if best_v is None or v > best_v:
            best, best_v = name, v
    return best


def parse_compat(version_py: str) -> dict:
    """Extracts VERSION / AUTH_PROTOCOL / MIN_APP_VERSION literals without executing the file."""
    out: dict = {}
    try:
        tree = ast.parse(version_py)
    except (SyntaxError, ValueError):
        return out
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            continue
        name = node.targets[0].id
        if not isinstance(node.value, ast.Constant):
            continue
        val = node.value.value
        if name in ("VERSION", "MIN_APP_VERSION") and isinstance(val, str) and parse_version(val):
            out[name.lower()] = val
        elif name == "AUTH_PROTOCOL" and isinstance(val, int) and not isinstance(val, bool) and 0 < val < 1000:
            out["auth_protocol"] = val
    return out


def check_now() -> dict:
    """Runs one network check and stores the result in the cache (never raises)."""
    cache = _load_cache()
    now = time.time()
    try:
        tag = latest_stable_tag(_get(TAGS_URL))
        if not tag:
            raise ValueError("no release tags")
        compat = parse_compat(_get(VERSION_FILE_URL.format(tag=tag)).decode("utf-8", "replace"))
        latest = {
            "version": tag[1:],
            # Releases before the compat fields existed all spoke protocol 2.
            "auth_protocol": int(compat.get("auth_protocol", 2)),
            "min_app_version": str(compat.get("min_app_version", "")),
        }
        cache.update(checked_at=now, latest=latest, error="")
    except (OSError, ValueError, urllib.error.URLError) as exc:
        # Offline or GitHub unreachable: keep the last good result, retry later, stay silent.
        cache.update(checked_at=now - CHECK_INTERVAL + RETRY_AFTER_ERROR, error=type(exc).__name__)
    _save_cache(cache)
    return cache


def maybe_check_async(*, force: bool = False) -> bool:
    """Starts a background check if enabled and due; returns True if one was started."""
    if not enabled():
        return False
    if not force and time.time() - float(_load_cache().get("checked_at") or 0) < CHECK_INTERVAL:
        return False
    if not _CHECK_LOCK.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            with qc.file_lock(_cache_path()):
                # Another process may have checked while we waited for the lock.
                if force or time.time() - float(_load_cache().get("checked_at") or 0) >= CHECK_INTERVAL:
                    check_now()
        finally:
            _CHECK_LOCK.release()

    threading.Thread(target=_run, name="hyprlink-update-check", daemon=True).start()
    return True


def is_important(latest: dict) -> bool:
    """Desktop and app must be updated together: protocol change or a higher minimum app version."""
    if int(latest.get("auth_protocol") or AUTH_PROTOCOL) != AUTH_PROTOCOL:
        return True
    return newer(str(latest.get("min_app_version") or ""), MIN_APP_VERSION)


def changes_url(latest_version: str) -> str:
    """GitHub comparison of the installed and the new tag (both validated version strings)."""
    if not (parse_version(latest_version) and parse_version(VERSION)):
        return f"https://github.com/{REPO}/tags"
    return f"https://github.com/{REPO}/compare/v{VERSION}...v{latest_version}"


def status() -> dict:
    """Banner state for the GUI and tray (reads the cache only; no network)."""
    on = enabled()
    cache = _load_cache()
    latest = cache.get("latest") if isinstance(cache.get("latest"), dict) else {}
    latest_v = str(latest.get("version") or "")
    available = on and newer(latest_v, VERSION)
    important = available and is_important(latest)
    ignored = str(config.load_user_config().get("update_ignored_version") or "")
    snoozed = float(cache.get("snoozed_until") or 0) > time.time() and cache.get("snoozed_version") == latest_v
    hidden = snoozed or (not important and ignored == latest_v)
    return {
        "enabled": on,
        "current": VERSION,
        "latest": latest_v if available else "",
        "available": available,
        "important": important,
        "ignorable": available and not important,
        "show_banner": available and not hidden,
        "min_app_version": str(latest.get("min_app_version") or "") if available else "",
        "url": changes_url(latest_v) if available else "",
        "checked_at": int(cache.get("checked_at") or 0),
    }


def snooze() -> dict:
    """'Later': hides the banner for 24 h (also for important updates)."""
    with qc.file_lock(_cache_path()):
        cache = _load_cache()
        latest_v = str((cache.get("latest") or {}).get("version") or "")
        cache.update(snoozed_until=time.time() + SNOOZE_SECONDS, snoozed_version=latest_v)
        _save_cache(cache)
    return status()


def ignore() -> dict:
    """'Ignore this version': stored in the config until a newer version appears."""
    st = status()
    if not st["available"]:
        return {**st, "ok": False, "error": "No update to ignore."}
    if st["important"]:
        return {**st, "ok": False, "error": "This update changes pairing/protocol and cannot be ignored, only postponed."}
    config.save_user_config({"update_ignored_version": st["latest"]})
    return {**status(), "ok": True}


# ---------------------------------------------------------------------------
# App <-> desktop compatibility of paired phones
# ---------------------------------------------------------------------------
def app_compat_warnings(app_versions: dict, device_names: dict[str, str]) -> list[dict]:
    """Warnings for paired phones whose reported app version is older than MIN_APP_VERSION.

    Phones that never reported a version (apps before 2.4) are not flagged: unknown is not
    evidence of a mismatch.
    """
    out = []
    for device_id, rec in (app_versions or {}).items():
        if device_id not in device_names or not isinstance(rec, dict):
            continue
        ver = str(rec.get("version") or "")
        if parse_version(ver) and newer(MIN_APP_VERSION, ver):
            out.append({
                "device_id": device_id,
                "name": device_names.get(device_id) or "Phone",
                "app_version": ver,
                "min_app_version": MIN_APP_VERSION,
            })
    return out
