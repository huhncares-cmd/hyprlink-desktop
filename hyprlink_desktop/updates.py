"""Opt-out update check against the GitHub releases of hyprlink-desktop and hyprlink-shell.

Only published releases count: a tag or a commit without one is never offered. The shell (the
Quickshell dotfiles) is only looked up when it is installed here, see `shell_version`.

Privacy and safety:
- By itself at most one check per 24 h (shared cache, cross-process lock); offline stays silent.
  Settings can turn that off; then only "Check now" asks GitHub.
- A check is two plain HTTPS GETs (the newest release, then version.py of its tag on
  raw.githubusercontent.com), one more with the shell, with certificate verification, no
  redirects, a size cap and a generic User-Agent. No identifiers or local data are sent.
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
from .i18n import tr
from .version import AUTH_PROTOCOL, MIN_APP_VERSION, VERSION

REPO = "huhncares-cmd/hyprlink-desktop"
SHELL_REPO = "huhncares-cmd/hyprlink-shell"
LATEST_URL = "https://api.github.com/repos/{repo}/releases/latest"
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


def shell_version() -> str:
    """Version of the hyprlink-shell dotfiles in use, '' without them.

    `shell.qml` is a link into the checkout, so the file next to its target is found even when the
    dotfiles were pulled but not linked again.
    """
    try:
        folder = (config.XDG_CONFIG_HOME / "quickshell" / "shell.qml").resolve(strict=True).parent
        raw = (folder / "hyprlink-shell.version").read_text(encoding="utf-8")[:32].strip()
    except (OSError, ValueError, RuntimeError):
        return ""
    return raw if parse_version(raw) else ""


def enabled() -> bool:
    """Whether it checks by itself; "Check now" always works."""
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


def release_tag(release_json: bytes) -> str:
    """`vX.Y.Z` of a published, stable release; anything else is ''."""
    release = json.loads(release_json.decode("utf-8"))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return ""
    tag = str(release.get("tag_name") or "")
    return tag if _TAG_RE.match(tag) else ""


def _latest_release(repo: str) -> str:
    """Tag of the newest release; '' while the repository has none."""
    try:
        return release_tag(_get(LATEST_URL.format(repo=repo)))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return ""
        raise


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
        tag = _latest_release(REPO)
        if tag:
            compat = parse_compat(_get(VERSION_FILE_URL.format(tag=tag)).decode("utf-8", "replace"))
            cache["latest"] = {
                "version": tag[1:],
                # Releases before the compat fields existed all spoke protocol 2.
                "auth_protocol": int(compat.get("auth_protocol", 2)),
                "min_app_version": str(compat.get("min_app_version", "")),
            }
        if shell_version():
            shell_tag = _latest_release(SHELL_REPO)
            if shell_tag:
                cache["latest_shell"] = {"version": shell_tag[1:]}
        cache.update(checked_at=now, error="")
    except (OSError, ValueError, urllib.error.URLError) as exc:
        # Offline or GitHub unreachable: keep the last good result, retry later, stay silent.
        cache.update(checked_at=now - CHECK_INTERVAL + RETRY_AFTER_ERROR, error=type(exc).__name__)
    _save_cache(cache)
    return cache


def maybe_check_async(*, force: bool = False) -> bool:
    """Starts a background check if it is wanted and due; returns True if one was started.

    `force` is for "Check now": the user asked, so neither the switch nor the last check matter.
    """
    if not force and not enabled():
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


def release_url(repo: str, version: str) -> str:
    """Page of a release with its notes (only for a validated version string)."""
    if not parse_version(version):
        return f"https://github.com/{repo}/releases"
    return f"https://github.com/{repo}/releases/tag/v{version}"


def _shell_status(cache: dict) -> dict:
    """The same for the dotfiles; they have no protocol, so an update is never important."""
    current = shell_version()
    latest = cache.get("latest_shell") if isinstance(cache.get("latest_shell"), dict) else {}
    latest_v = str(latest.get("version") or "")
    available = bool(current) and newer(latest_v, current)
    snoozed = float(cache.get("shell_snoozed_until") or 0) > time.time() and cache.get("shell_snoozed_version") == latest_v
    ignored = str(config.load_user_config().get("update_ignored_shell_version") or "") == latest_v
    return {
        "current": current,
        "latest": latest_v if available else "",
        "available": available,
        "show_banner": enabled() and available and not snoozed and not ignored,
        "url": release_url(SHELL_REPO, latest_v) if available else "",
    }


def status() -> dict:
    """Banner state for the GUI and tray (reads the cache only; no network).

    With the daily check off nothing shows up by itself; the settings page still names the result
    of the last "Check now".
    """
    cache = _load_cache()
    latest = cache.get("latest") if isinstance(cache.get("latest"), dict) else {}
    latest_v = str(latest.get("version") or "")
    available = newer(latest_v, VERSION)
    important = available and is_important(latest)
    ignored = str(config.load_user_config().get("update_ignored_version") or "")
    snoozed = float(cache.get("snoozed_until") or 0) > time.time() and cache.get("snoozed_version") == latest_v
    hidden = snoozed or (not important and ignored == latest_v)
    return {
        "enabled": enabled(),
        "current": VERSION,
        "latest": latest_v if available else "",
        "available": available,
        "important": important,
        "ignorable": available and not important,
        "show_banner": enabled() and available and not hidden,
        "min_app_version": str(latest.get("min_app_version") or "") if available else "",
        "url": release_url(REPO, latest_v) if available else "",
        "checking": _CHECK_LOCK.locked(),
        "checked_at": int(cache.get("checked_at") or 0),
        "error": str(cache.get("error") or ""),
        "shell": _shell_status(cache),
    }


def snooze(*, shell: bool = False) -> dict:
    """'Later': hides the banner for 24 h (also for important updates)."""
    with qc.file_lock(_cache_path()):
        cache = _load_cache()
        if shell:
            version = str((cache.get("latest_shell") or {}).get("version") or "")
            cache.update(shell_snoozed_until=time.time() + SNOOZE_SECONDS, shell_snoozed_version=version)
            _save_cache(cache)
            return status()
        latest_v = str((cache.get("latest") or {}).get("version") or "")
        cache.update(snoozed_until=time.time() + SNOOZE_SECONDS, snoozed_version=latest_v)
        _save_cache(cache)
    return status()


def ignore(*, shell: bool = False) -> dict:
    """'Ignore this version': stored in the config until a newer version appears."""
    st = status()
    if shell:
        if not st["shell"]["available"]:
            return {**st, "ok": False, "error": tr("No update available")}
        config.save_user_config({"update_ignored_shell_version": st["shell"]["latest"]})
        return {**status(), "ok": True}
    if not st["available"]:
        return {**st, "ok": False, "error": tr("No update available")}
    if st["important"]:
        return {**st, "ok": False, "error": tr("This update is required for pairing and can't be ignored")}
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
                "name": device_names.get(device_id) or tr("Phone"),
                "app_version": ver,
                "min_app_version": MIN_APP_VERSION,
            })
    return out
