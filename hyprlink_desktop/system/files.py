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

# What the phone may open on the PC: files that are only shown or played. A list of what is dangerous
# would never be complete, because every installed program adds types of its own.
_OPEN_EXTS = frozenset("""
    .pdf .epub .djvu .txt .md .log .csv .tsv .json .yaml .yml .toml .ini .conf .tex .srt .vtt .ics .vcf .eml
    .doc .docx .odt .rtf .xls .xlsx .ods .ppt .pptx .odp .pages .numbers .key
    .png .jpg .jpeg .gif .webp .avif .heic .heif .bmp .tif .tiff .ico .psd .xcf .kra .raw .dng .cr2 .nef .arw
    .mp4 .m4v .mkv .webm .mov .avi .mpg .mpeg .3gp .ts .mp3 .m4a .aac .ogg .oga .opus .flac .wav .wma .mid
    .zip .tar .gz .tgz .xz .bz2 .zst .7z .rar
    .c .h .cc .cpp .hpp .rs .go .java .kt .swift .cs .css .scss .sql .dart .diff .patch .gpx .stl .ttf .otf
""".split())


def _bridge_state_roots() -> list[Path]:
    """HyprLink's own credentials, the only part of ~ the file browser never serves.

    The data dir holds the TLS private key, the paired-device and session stores, and the
    config dir the bridge configuration. Handing those to a phone would let it impersonate
    the desktop or mint sessions, which is more than shell access gives a single device.
    """
    roots: list[Path] = []
    for candidate in (config.data_dir(), config.config_file_path().parent, config.runtime_dir()):
        try:
            roots.append(candidate.expanduser().resolve())
        except OSError:
            pass
    return roots


def safe_user_path(raw: str) -> Path | None:
    """Resolves `raw` to a path inside the user's home, excluding HyprLink's own state.

    Everything else in ~ (dotfiles included) is reachable: the files module sits behind the
    Vault by default, and a Vault-unlocked phone can read the same files through the terminal.
    """
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None
    home = qc.HOME.resolve()
    if not path.is_relative_to(home):
        return None
    for root in _bridge_state_roots():
        if path == root or path.is_relative_to(root):
            return None
    return path


def list_directory(raw_dir: str = "", *, show_hidden: bool = False) -> dict:
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    target = safe_user_path(raw_dir) if raw_dir else shared
    if not target or not target.is_dir():
        target = shared
    entries = []
    home_resolved = qc.HOME.resolve()
    # A configured share folder may live outside ~: there only symlinks need the home check.
    target_in_home = target.resolve().is_relative_to(home_resolved)
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if not show_hidden and p.name.startswith("."):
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
        if len(entries) >= 300:
            break
    parent = target.parent if target != home_resolved else home_resolved
    return {
        "ok": True,
        "dir": str(target),
        "parent": str(parent),
        "shared_dir": str(shared),
        "show_hidden": show_hidden,
        "directories": [e for e in entries if e["is_dir"]],
        "files": [e for e in entries if not e["is_dir"]],
    }


def claim_incoming_name(filename: str) -> Path:
    """Creates an empty file for something from the phone, under a name that is still free."""
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    base = shared / qc.sanitize_filename(filename, f"upload_{int(time.time())}.bin")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    candidates = [base, shared / f"{base.stem}_{int(time.time())}{base.suffix}"]
    for _ in range(12):
        candidates.append(shared / f"{base.stem}_{int(time.time())}_{secrets.token_hex(3)}{base.suffix}")
    for dest in candidates:
        try:
            os.close(os.open(dest, flags, 0o644))
            return dest
        except FileExistsError:
            continue
    raise OSError("Could not allocate unique destination filename")


def save_incoming_file(filename: str, data: bytes) -> Path:
    dest = claim_incoming_name(filename)
    dest.write_bytes(data)
    return dest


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
        if p.suffix.lower() not in _OPEN_EXTS:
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
        umask=qc.user_umask(),
    )
    return True


def theme_palette() -> dict:
    from .. import theme as theme_mod
    return theme_mod.resolve_theme()


def json_dumps(data) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")
