"""Safe user file browsing, incoming uploads, xdg-open, and theme helpers."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from .. import clipboard as clip
from .. import common as qc
from .. import config

_BLOCKED_PARTS = {
    ".ssh", ".gnupg", ".password-store", ".codex", ".aws", ".kube", ".docker", ".pki", "keyrings",
    "quickshell-ai", "hyprlink", ".git-credentials", ".netrc", "google-chrome", "chromium", "BraveSoftware", ".mozilla",
    ".env", ".npmrc", ".pypirc", ".bash_history", ".zsh_history", ".histfile", ".python_history", ".mysql_history",
    ".psql_history",
}

_BLOCKED_SUBPATHS = (
    (".config", "gh"),
    (".config", "hyprlink"),
    (".local", "share", "hyprlink"),
    (".local", "share", "keyrings"),
    ("ai-memory",),
)

_BLOCKED_OPEN_EXTS = frozenset({
    ".desktop", ".sh", ".bash", ".zsh", ".fish", ".csh", ".ksh",
    ".py", ".pl", ".rb", ".js", ".mjs", ".cjs", ".jar",
    ".appimage", ".run", ".bin", ".elf", ".exe", ".msi", ".bat", ".cmd", ".ps1",
})


def _dynamic_blocked_roots() -> list[Path]:
    from .. import ai_storage

    roots: list[Path] = []
    for candidate in (
        config.data_dir(),
        config.config_file_path().parent,
        ai_storage.MEMORY_DIR,
    ):
        try:
            roots.append(candidate.expanduser().resolve())
        except OSError:
            pass
    return roots


def safe_user_path(raw: str) -> Path | None:
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None
    home = qc.HOME.resolve()
    if not path.is_relative_to(home):
        return None
    rel_parts = path.relative_to(home).parts
    if any(part in _BLOCKED_PARTS or part.startswith(".env.") for part in rel_parts):
        return None
    for sub in _BLOCKED_SUBPATHS:
        if len(rel_parts) >= len(sub) and rel_parts[: len(sub)] == sub:
            return None
    for root in _dynamic_blocked_roots():
        if path == root or path.is_relative_to(root):
            return None
    return path


def list_directory(raw_dir: str = "") -> dict:
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    target = safe_user_path(raw_dir) if raw_dir else shared
    if not target or not target.is_dir():
        target = shared
    entries = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append({
            "name": p.name,
            "path": str(p),
            "is_dir": p.is_dir(),
            "size": st.st_size if p.is_file() else 0,
            "mtime": int(st.st_mtime),
        })
    parent = target.parent if target != qc.HOME else qc.HOME
    return {
        "ok": True,
        "dir": str(target),
        "parent": str(parent),
        "shared_dir": str(shared),
        "directories": [e for e in entries if e["is_dir"]],
        "files": [e for e in entries if not e["is_dir"]],
    }


def save_incoming_file(filename: str, data: bytes) -> Path:
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    name = qc.sanitize_filename(filename, f"upload_{int(time.time())}.bin")
    dest = shared / name
    if dest.exists():
        dest = shared / f"{dest.stem}_{int(time.time())}{dest.suffix}"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return dest


def write_clipboard_media(data: bytes, mime: str, filename: str = "", *, source: str = "phone") -> dict:
    return clip.write_clipboard_media(data, mime, filename, source=source)


def is_safe_open_target(target: str) -> bool:
    clean = (target or "").strip()
    if not clean or any(ch in clean for ch in "\r\n\x00"):
        return False
    if clean.startswith(("https://", "http://")):
        return True
    p = safe_user_path(clean)
    if p is None or not p.exists():
        return False
    if p.is_file():
        if p.suffix.lower() in _BLOCKED_OPEN_EXTS:
            return False
        if os.access(p, os.X_OK):
            return False
    return True


def xdg_open(target: str) -> bool:
    if not is_safe_open_target(target):
        return False
    clean = (target or "").strip()
    if clean.startswith(("https://", "http://")):
        resolved_target = clean
    else:
        p = safe_user_path(clean)
        if p is None:
            return False
        resolved_target = str(p)
    # resolved_target is guaranteed to start with http://, https://, or an absolute '/' path
    # (never '-'), and xdg-open 1.2.x rejects '--' as an unknown option.
    subprocess.Popen(
        ["xdg-open", resolved_target],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=qc.wayland_env(),
        start_new_session=True,
    )
    return True


def theme_palette() -> dict:
    from .. import theme as theme_mod
    return theme_mod.resolve_theme()


def json_dumps(data) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")
