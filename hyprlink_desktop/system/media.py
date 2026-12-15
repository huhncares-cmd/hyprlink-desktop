"""MPRIS media control (playerctl), PipeWire volume (wpctl), album art, and desktop audio streaming."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from .. import clipboard as clip
from .. import common as qc

_MEDIA_SIG_KEYS = ("player", "status", "title", "artist", "album", "art_url", "length_sec", "volume", "muted")
_IMAGE_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF")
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
    state["sig"] = hashlib.sha1("|".join(str(state[k]) for k in _MEDIA_SIG_KEYS).encode()).hexdigest()[:16]
    return state


def wait_for_media_change(
    since: str,
    timeout: float,
    clip_seq: int = -1,
    *,
    include_media: bool = True,
    include_clipboard: bool = True,
    is_authorized: Callable[[], bool] | None = None,
) -> dict:
    deadline = time.time() + max(1.0, min(timeout, 30.0))
    last_auth = time.monotonic()
    if not include_media:
        while time.time() < deadline:
            if is_authorized is not None and time.monotonic() - last_auth >= 2.0:
                last_auth = time.monotonic()
                if not is_authorized():
                    return {"ok": False, "revoked": True}
            if include_clipboard and clip_seq >= 0 and clip.clipboard_seq() > clip_seq:
                break
            time.sleep(0.6)
        res: dict = {"ok": True, "sig": since, "playing": False, "status": "Stopped"}
        if include_clipboard:
            res["clipboard"] = clip.clipboard_live_state()
        return res

    state = media_state()
    while state["sig"] == since and time.time() < deadline:
        if is_authorized is not None and time.monotonic() - last_auth >= 2.0:
            last_auth = time.monotonic()
            if not is_authorized():
                return {"ok": False, "revoked": True}
        if include_clipboard and clip_seq >= 0 and clip.clipboard_seq() > clip_seq:
            break
        time.sleep(0.6)
        state = media_state()
    if include_clipboard:
        state["clipboard"] = clip.clipboard_live_state()
    return state


def media_control(action: str = "", volume: int | None = None, position: float | None = None) -> dict:
    if position is not None:
        qc.run(["playerctl", "position", f"{max(0.0, float(position)):.1f}"])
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


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())
_ART_FILE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def _is_public_art_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return False
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


def media_art() -> tuple[bytes, str] | None:
    url = media_state().get("art_url", "")
    if not url:
        return None
    if _ART_CACHE["url"] == url:
        return (_ART_CACHE["data"], _ART_CACHE["mime"]) if _ART_CACHE["data"] else None
    data = b""
    try:
        if url.startswith("file://"):
            from .files import safe_user_path

            path = safe_user_path(urllib.parse.unquote(url[7:]))
            if path and path.is_file() and path.suffix.lower() in _ART_FILE_EXTS and path.stat().st_size <= _ART_MAX:
                data = path.read_bytes()
        elif url.startswith(("https://", "http://")) and _is_public_art_url(url):
            req = urllib.request.Request(url, headers={"User-Agent": "HyprLink"})
            with _NO_REDIRECT_OPENER.open(req, timeout=5) as resp:
                data = resp.read(_ART_MAX + 1)
    except (OSError, ValueError, urllib.error.URLError):
        data = b""
    valid = (
        data
        and len(data) <= _ART_MAX
        and data.startswith(_IMAGE_MAGIC)
        and (not data.startswith(b"RIFF") or data[8:12] == b"WEBP")
    )
    mime = {b"\x89P": "image/png", b"GI": "image/gif", b"RI": "image/webp"}.get(data[:2], "image/jpeg") if valid else ""
    _ART_CACHE.update(url=url, data=data if valid else b"", mime=mime)
    return (data, mime) if valid else None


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
