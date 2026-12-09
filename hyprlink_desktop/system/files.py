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
}


def safe_user_path(raw: str) -> Path | None:
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None
    if not path.is_relative_to(qc.HOME.resolve()):
        return None
    if any(part in _BLOCKED_PARTS for part in path.relative_to(qc.HOME.resolve()).parts):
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
    return clip.write_clipboard_media(data, mime, filename, source=source, save_file_cb=save_incoming_file)


def xdg_open(target: str) -> None:
    subprocess.Popen(
        ["xdg-open", target],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=qc.wayland_env(),
        start_new_session=True,
    )


def theme_palette() -> dict:
    from .. import theme as theme_mod
    return theme_mod.resolve_theme()


def json_dumps(data) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")
