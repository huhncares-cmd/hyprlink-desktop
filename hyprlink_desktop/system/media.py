"""MPRIS media control (playerctl), PipeWire volume (wpctl), album art, and desktop audio streaming."""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from .. import clipboard as clip
from .. import common as qc
from .. import events

_MEDIA_SIG_KEYS = ("player", "status", "title", "artist", "album", "art_url", "length_sec", "volume", "muted")
_IMAGE_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF")
_SETTLE = 0.25
_ART_MAX = 6 * 1024 * 1024
_ART_CACHE: dict = {"url": "", "data": b"", "mime": ""}


def media_state() -> dict:
    vol, muted = 0, False
    res = qc.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=1.5)
    if res and res.returncode == 0:
        muted = "MUTED" in res.stdout
        m = re.search(r"(\d+\.\d+)", res.stdout)
        vol = round(float(m.group(1)) * 100) if m else 0
    fields = ["playerName", "status", "title", "artist", "album", "mpris:artUrl", "position", "mpris:length"]
    res = qc.run(["playerctl", "metadata", "--format", "\t".join("{{%s}}" % f for f in fields)], timeout=1.5)
    parts = res.stdout.rstrip("\n").split("\t") if res and res.returncode == 0 else []
    parts += [""] * (len(fields) - len(parts))

    def secs(raw: str) -> int:
        try:
            return int(float(raw or 0) // 1_000_000)
        except ValueError:
            return 0

    status = parts[1] or "Stopped"
    state = {
        "ok": True,
        "volume": vol,
        "muted": muted,
        "player": parts[0],
        "status": status,
        "playing": status == "Playing",
        "title": parts[2],
        "artist": parts[3],
        "album": parts[4],
        "art_url": parts[5],
        "position_sec": secs(parts[6]),
        "length_sec": secs(parts[7]),
    }
    parts = [str(state[k]) for k in _MEDIA_SIG_KEYS] + [str(_JUMPS.seen(state))]
    state["sig"] = hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]
    return state


class _Jumps:
    """Counts how often somebody moved to another place in the track.

    The position changes all the time and the phone counts along by itself. It only has to hear
    about a position that does not follow from the last one. The signal `Seeked` alone is not
    enough: some players send it all the time, others never.
    """

    TOLERANCE = 2.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._count = 0
        self._track, self._at, self._playing, self._when = "", 0, False, 0.0

    def seen(self, state: dict) -> int:
        track, at, now = f"{state['player']}|{state['title']}", state["position_sec"], time.monotonic()
        with self._lock:
            if (track, at, state["playing"]) == (self._track, self._at, self._playing):
                return self._count  # Paused, or a player that only tells its position now and then.
            expected = self._at + (now - self._when if self._playing else 0.0)
            if track == self._track and at != self._at and abs(at - expected) > self.TOLERANCE:
                self._count += 1
            self._track, self._at, self._playing, self._when = track, at, state["playing"], now
            return self._count

    def asked(self) -> None:
        """The phone moved it. It has to hear about the result, also if the player refused."""
        with self._lock:
            self._count += 1


_JUMPS = _Jumps()


def wait_for_media_change(
    since: str,
    timeout: float,
    clip_seq: int = -1,
    *,
    include_media: bool = True,
    include_clipboard: bool = True,
    is_authorized: Callable[[], bool] | None = None,
    pushes: Callable[[], str] | None = None,
    push_seen: str = "",
) -> dict:
    """Answers when the player, the volume or the clipboard changed, at the latest after `timeout`.

    `pushes` names what waits for the phone. The answer comes at once if the phone was not told yet.
    """
    # Apps that do not ask for pushes ask again before the PC shows them as away.
    deadline = time.monotonic() + max(1.0, min(timeout, 120.0 if pushes else 30.0))
    checked = time.monotonic()

    def news() -> bool:
        nonlocal push_seen
        if pushes is not None:
            push = pushes()
            if not push:
                push_seen = ""  # Fetched. The same thing may be sent once more.
            elif push != push_seen:
                return True
        return include_clipboard and clip_seq >= 0 and clip.clipboard_seq() > clip_seq

    with contextlib.ExitStack() as watching:
        if include_media:
            watching.enter_context(events.PLAYER.needed())
            watching.enter_context(events.VOLUME.needed())
        seen = events.CHANGES.count
        state = media_state() if include_media else {"ok": True, "sig": since, "playing": False, "status": "Stopped"}
        while state["sig"] == since and not news():
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if is_authorized is not None and time.monotonic() - checked >= 2.0:
                checked = time.monotonic()
                if not is_authorized():
                    return {"ok": False, "revoked": True}
            reported = not include_media or (events.PLAYER.alive and events.VOLUME.alive)
            changed = events.CHANGES.wait(seen, min(left, 2.0 if reported else 1.0)) != seen
            if include_media and (changed or not reported):
                time.sleep(_SETTLE)  # A new track is reported in several steps.
                seen = events.CHANGES.count
                state = media_state()
            elif changed:
                seen = events.CHANGES.count
    if pushes is not None:
        state["push"] = pushes()
    if include_clipboard:
        state["clipboard"] = clip.clipboard_live_state()
    return state


def media_control(action: str = "", volume: int | None = None, position: float | None = None) -> dict:
    if position is not None:
        qc.run(["playerctl", "position", f"{max(0.0, float(position)):.1f}"])
        _JUMPS.asked()
        events.CHANGES.notify()
    if volume is not None:
        vol = max(0, min(150, int(volume)))
        qc.run(["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", f"{vol}%"])
        if vol > 0:
            qc.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
    commands = {
        "play_pause": ["playerctl", "play-pause"],
        "play": ["playerctl", "play"],
        "pause": ["playerctl", "pause"],
        "next": ["playerctl", "next"],
        "prev": ["playerctl", "previous"],
        "previous": ["playerctl", "previous"],
        "mute": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
        "volume_up": ["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", "5%+"],
        "volume_down": ["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", "5%-"],
    }
    if action in commands:
        qc.run(commands[action])
    return media_state()


_ART_FILE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_TMP_ART_PREFIXES = (
    ".com.google.Chrome",
    ".org.chromium.Chromium",
    ".com.brave.Browser",
    ".com.vivaldi.Vivaldi",
    ".com.opera.",
    ".com.microsoft.Edge",
    "firefox-mpris",
    "zen-mpris",
    "chromium-mpris",
    "plasma-browser-integration",
    "mpris-",
)
_TMP_ART_SUBDIRS = frozenset({"firefox-mpris", "zen-mpris", "chromium-mpris", "media-art"})


def _read_regular_art_file(path: Path, *, require_owner: bool = False) -> bytes:
    """Reads a regular non-symlink local file up to _ART_MAX bytes via O_NOFOLLOW."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return b""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > _ART_MAX:
            return b""
        if require_owner and st.st_uid != os.getuid():
            return b""
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read(_ART_MAX + 1)
    except OSError:
        return b""
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _is_allowed_local_art_path(raw_path: str) -> tuple[Path, bool] | None:
    """Validates a local MPRIS file:// artwork path.

    Returns (resolved_path, require_owner) if permitted, else None.
    Supports:
      1. User-owned browser/player MPRIS temp files in /tmp (e.g. Chrome/Chromium extensionless temp files)
      2. Firefox/Zen dedicated firefox-mpris artwork directories
      3. ~/.cache and $XDG_RUNTIME_DIR (excluding private HyprLink/Quickshell AI directories)
      4. Standard user media files under ~ (via safe_user_path, requiring an image file extension)
    """
    from .files import safe_user_path

    if not raw_path or "\x00" in raw_path:
        return None
    raw = Path(raw_path)
    try:
        if raw.is_symlink():
            return None
        resolved = raw.expanduser().resolve(strict=True)
    except (OSError, ValueError):
        return None

    home = qc.HOME.resolve()
    tmp_root = Path(tempfile.gettempdir()).resolve()
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}").resolve()

    if resolved.parent == tmp_root and resolved.name.startswith(_TMP_ART_PREFIXES):
        return (resolved, True)
    if resolved.is_relative_to(tmp_root):
        rel_tmp = resolved.relative_to(tmp_root).parts
        if len(rel_tmp) >= 2 and rel_tmp[0] in _TMP_ART_SUBDIRS:
            return (resolved, True)

    for browser_dir in (home / ".mozilla", home / ".zen"):
        try:
            broot = browser_dir.resolve()
        except OSError:
            continue
        if resolved.is_relative_to(broot) and "firefox-mpris" in resolved.relative_to(broot).parts[:-1]:
            return (resolved, True)

    cache_root = (home / ".cache").resolve()
    blocked_dirs = (
        (runtime / "quickshell-ai").resolve(),
        (runtime / "hyprlink").resolve(),
        (cache_root / "quickshell-ai").resolve(),
        (cache_root / "hyprlink").resolve(),
    )
    if any(resolved == blk or blk in resolved.parents for blk in blocked_dirs):
        return None
    if resolved.is_relative_to(cache_root) or resolved.is_relative_to(runtime):
        return (resolved, True)

    safe = safe_user_path(str(resolved))
    if safe and safe.suffix.lower() in _ART_FILE_EXTS:
        return (safe, False)
    return None


def _resolve_public_art_ip(url: str) -> tuple[urllib.parse.ParseResult, str, int] | None:
    """Resolves `url` and validates every returned IP is globally routable (blocking loopback, LAN, CGNAT/Tailscale, etc.)."""
    try:
        parsed = urllib.parse.urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return None
    if parsed.scheme not in ("https", "http") or not parsed.hostname or not (1 <= port <= 65535):
        return None
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return None
    if not infos:
        return None
    validated_ip = ""
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            return None
        if not validated_ip:
            validated_ip = str(ip)
    return (parsed, validated_ip, port) if validated_ip else None


def _is_public_art_url(url: str) -> bool:
    return _resolve_public_art_ip(url) is not None


def _fetch_pinned_public_art(url: str) -> bytes:
    """Fetches album art by connecting directly to the validated IP (preventing DNS rebinding & redirects)."""
    import http.client
    import ssl

    resolved = _resolve_public_art_ip(url)
    if not resolved:
        return b""
    parsed, ip_str, port = resolved
    host = parsed.hostname or ""
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    host_header = f"[{host}]" if ":" in host else host
    default_port = 443 if parsed.scheme == "https" else 80
    if port != default_port:
        host_header = f"{host_header}:{port}"

    conn: http.client.HTTPConnection | None = None
    try:
        if parsed.scheme == "https":
            ctx = ssl.create_default_context()
            raw_sock = socket.create_connection((ip_str, port), timeout=5)
            try:
                tls_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
            except Exception:
                raw_sock.close()
                raise
            conn = http.client.HTTPSConnection(host, port, timeout=5, context=ctx)
            conn.sock = tls_sock
        else:
            conn = http.client.HTTPConnection(ip_str, port, timeout=5)
        conn.request("GET", path, headers={"Host": host_header, "User-Agent": "HyprLink", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status != 200:
            return b""
        return resp.read(_ART_MAX + 1)
    except (OSError, ValueError, ssl.SSLError, http.client.HTTPException):
        return b""
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def media_art() -> tuple[bytes, str] | None:
    url = media_state().get("art_url", "")
    if not url:
        return None
    if _ART_CACHE["url"] == url and _ART_CACHE["data"]:
        return (_ART_CACHE["data"], _ART_CACHE["mime"])
    data = b""
    try:
        if url.startswith("file://"):
            allowed = _is_allowed_local_art_path(urllib.parse.unquote(url[7:]))
            if allowed:
                path, require_owner = allowed
                data = _read_regular_art_file(path, require_owner=require_owner)
        elif url.startswith(("https://", "http://")):
            data = _fetch_pinned_public_art(url)
    except (OSError, ValueError):
        data = b""
    valid = (
        data
        and len(data) <= _ART_MAX
        and data.startswith(_IMAGE_MAGIC)
        and (not data.startswith(b"RIFF") or data[8:12] == b"WEBP")
    )
    mime = {b"\x89P": "image/png", b"GI": "image/gif", b"RI": "image/webp"}.get(data[:2], "image/jpeg") if valid else ""
    if valid:
        _ART_CACHE.update(url=url, data=data, mime=mime)
        return (data, mime)
    return None


def start_desktop_audio_stream(rate: int = 48000, channels: int = 2) -> subprocess.Popen | None:
    rate = max(16000, min(48000, int(rate)))
    channels = 1 if int(channels) == 1 else 2
    sink_res = qc.run(["pactl", "get-default-sink"], timeout=1.5)
    sink = sink_res.stdout.strip() if sink_res and sink_res.returncode == 0 else ""
    device = f"{sink}.monitor" if sink else "@DEFAULT_MONITOR@"
    if shutil.which("parecord"):
        cmd = [
            "parecord",
            "--device", device,
            f"--rate={rate}",
            f"--channels={channels}",
            "--format=s16le",
            "--raw",
            "--latency-msec=30",
        ]
    elif shutil.which("pw-record"):
        cmd = [
            "pw-record",
            "--target", "@DEFAULT_AUDIO_SINK@",
            "-P", "stream.capture.sink=true",
            "--rate", str(rate),
            "--channels", str(channels),
            "--format", "s16",
            "-",
        ]
    else:
        return None
    try:
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
