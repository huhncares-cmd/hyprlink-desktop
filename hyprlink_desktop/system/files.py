"""Safe user file browsing, incoming uploads, xdg-open, and theme helpers."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path

from .. import clipboard as clip
from .. import common as qc
from .. import config

_BLOCKED_PARTS = {
    ".ssh", ".gnupg", ".password-store", ".codex", ".aws", ".kube", ".docker", ".pki", "keyrings",
    "quickshell-ai", "hyprlink", ".git-credentials", ".netrc", "google-chrome", "chromium", "BraveSoftware", ".mozilla",
    ".env", ".envrc", ".npmrc", ".pypirc", ".pgpass", ".my.cnf", ".claude", ".gemini", ".huggingface",
    ".thunderbird", ".zen", ".bashrc", ".zshrc", ".profile", ".bash_profile", ".zprofile",
    ".bash_history", ".zsh_history", ".histfile", ".python_history", ".mysql_history", ".psql_history",
    "fish_history", "kwalletd",
}

_BLOCKED_SUBPATHS = (
    (".config", "gh"),
    (".config", "git", "credentials"),
    (".config", "gcloud"),
    (".config", "rclone"),
    (".config", "op"),
    (".config", "Bitwarden"),
    (".config", "KeePassXC"),
    (".config", "1password"),
    (".config", "vivaldi"),
    (".config", "microsoft-edge"),
    (".librewolf",),
    (".var", "app"),  # Flatpak app data: browser profiles, password managers, tokens
    (".config", "sops"),
    (".config", "age"),
    (".config", "tailscale"),
    (".config", "syncthing"),
    (".config", "hyprlink"),
    (".cargo", "credentials.toml"),
    (".local", "share", "hyprlink"),
    (".local", "share", "keyrings"),
    (".local", "share", "kwalletd"),
    (".local", "share", "fish", "fish_history"),
    ("ai-memory",),
)

# Sub-paths and hidden (dot) entries are matched case-insensitively (".config/keepassxc" vs
# ".config/KeePassXC", case-folding filesystems). Bare names such as "hyprlink" stay exact so the
# default share folder ~/Downloads/HyprLink is not swallowed by the ~/.config/hyprlink rule.
_BLOCKED_DOT_PARTS_CF = frozenset(p.casefold() for p in _BLOCKED_PARTS if p.startswith("."))
_BLOCKED_SUBPATHS_CF = tuple(tuple(p.casefold() for p in sub) for sub in _BLOCKED_SUBPATHS)

_BLOCKED_OPEN_EXTS = frozenset({
    ".desktop", ".directory", ".url", ".webloc",
    ".sh", ".bash", ".zsh", ".fish", ".csh", ".ksh",
    ".py", ".pyc", ".pl", ".rb", ".lua", ".php", ".js", ".mjs", ".cjs", ".jar", ".jnlp",
    ".html", ".htm", ".xhtml", ".svg", ".mhtml",
    ".appimage", ".run", ".bin", ".elf", ".deb", ".rpm", ".flatpakref", ".flatpakrepo",
    ".exe", ".msi", ".bat", ".cmd", ".ps1",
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
    raw_parts = path.relative_to(home).parts
    rel_parts = tuple(part.casefold() for part in raw_parts)
    if any(part in _BLOCKED_PARTS for part in raw_parts) or any(
        part in _BLOCKED_DOT_PARTS_CF or part.startswith((".env.", ".env_", ".env-"))
        for part in rel_parts
    ):
        return None
    for sub in _BLOCKED_SUBPATHS_CF:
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
    home_resolved = qc.HOME.resolve()
    target_in_home = target.resolve().is_relative_to(home_resolved)
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        if p.name.startswith("."):
            continue
        if (target_in_home or p.is_symlink()) and safe_user_path(str(p)) is None:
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
    parent = target.parent if target != home_resolved else home_resolved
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
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    base = shared / name
    candidates = [base, shared / f"{base.stem}_{int(time.time())}{base.suffix}"]
    for _ in range(12):
        candidates.append(shared / f"{base.stem}_{int(time.time())}_{secrets.token_hex(3)}{base.suffix}")
    for dest in candidates:
        try:
            fd = os.open(dest, flags, 0o644)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            return dest
        except FileExistsError:
            continue
    raise OSError("Could not allocate unique destination filename")


def write_clipboard_media(data: bytes, mime: str, filename: str = "", *, source: str = "phone") -> dict:
    return clip.write_clipboard_media(data, mime, filename, source=source)


_DNS_LABEL_RE = re.compile(r"^(?!-)[a-z0-9_-]{1,63}(?<!-)$")
_NUMERIC_HOST_RE = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]+)){0,3}$")


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None and _is_blocked_ip(mapped):
            return True
    return (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("0.0.0.0/8"))
    )


def _is_safe_url_host(host: str) -> bool:
    """Rejects loopback / link-local targets in every spelling a browser would accept.

    Browsers resolve legacy IPv4 forms ("2130706433", "0x7f000001", "0177.0.0.1", "127.1") and
    the whole *.localhost zone to the local machine, so they are normalised or refused here
    instead of falling through as "not an IP address".
    """
    host = host.strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host == "localhost.localdomain":
        return False
    try:
        return not _is_blocked_ip(ipaddress.ip_address(host.split("%", 1)[0]))
    except ValueError:
        pass
    if _NUMERIC_HOST_RE.match(host):
        try:
            legacy = ipaddress.IPv4Address(socket.inet_aton(host))
        except (OSError, ValueError):
            return False  # numeric-looking but not a valid address: refuse rather than guess
        return not _is_blocked_ip(legacy)
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    labels = ascii_host.split(".")
    if len(ascii_host) > 253 or not all(_DNS_LABEL_RE.match(label) for label in labels):
        return False
    # A purely numeric last label would be treated as an IPv4 address by URL parsers.
    return not labels[-1].isdigit()


def is_safe_open_target(target: str) -> bool:
    clean = (target or "").strip()
    if not clean or any(ch in clean for ch in "\r\n\x00\t"):
        return False
    if clean.startswith(("https://", "http://")):
        if any(ch.isspace() for ch in clean):
            return False
        try:
            parsed = urllib.parse.urlparse(clean)
            host = (parsed.hostname or "").strip().lower()
            _ = parsed.port
        except ValueError:
            return False
        return _is_safe_url_host(host)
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
