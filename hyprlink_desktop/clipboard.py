"""Standalone Wayland clipboard engine (text, images, and copied files).

Uses compiled wlr-data-control helpers (with password-manager hint filtering),
falls back to wl-paste / wl-copy when available, and optionally calls custom
desktop clipboard hooks (e.g. Quickshell IPC) if configured.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from . import common as qc
from . import config, events
from .i18n import tr

logger = logging.getLogger(__name__)
_CLIP_LOCK = threading.Lock()
_WLR_BUILD_LOCK = threading.Lock()
_CLIP_LAST = ""
_CLIP_LAST_SIG = ""
_CLIP_SEQ = 0
_CLIP_SOURCE = "desktop"
_CLIP_ITEM: dict = {"kind": "text", "text": "", "mime": "text/plain"}
_CLIP_WRITER_PROC: subprocess.Popen | None = None
CLIP_LIMIT = 25
_COPIED_FILES_MAX = 10
CLIP_MEDIA_MAX = 20 * 1024 * 1024
_SAFE_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,63}$")
_INLINE_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})


def sanitize_mime(raw: str | None) -> str:
    clean = (raw or "").split(";", 1)[0].strip().lower()
    if not _SAFE_MIME_RE.fullmatch(clean):
        return "application/octet-stream"
    return clean


def safe_media_response_headers(mime: str, filename: str) -> tuple[str, dict[str, str]]:
    """Returns safe (Content-Type, extra headers) preventing stored XSS and header injection."""
    clean_mime = sanitize_mime(mime)
    if clean_mime in _INLINE_IMAGE_MIMES:
        disp = qc.content_disposition("inline", filename)
        out_mime = clean_mime
    else:
        disp = qc.content_disposition("attachment", filename)
        out_mime = "application/octet-stream"
    return out_mime, {
        "Content-Disposition": disp,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }

_WLR_PASTE_SRC = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-dc.h"

struct offer {
    int secret;
    int best_prio;
    char mime[128];
};
static struct zwlr_data_control_manager_v1 *mgr;
static struct wl_seat *seat;
static struct zwlr_data_control_offer_v1 *selection;

static int mime_prio(const char *m) {
    if (!strcmp(m, "text/uri-list")) return 50;
    if (!strcmp(m, "image/gif")) return 41;  /* the others would only be its first picture */
    if (!strcmp(m, "image/png")) return 40;
    if (!strcmp(m, "image/jpeg")) return 38;
    if (!strcmp(m, "image/webp")) return 36;
    if (!strcmp(m, "text/plain;charset=utf-8")) return 20;
    if (!strcmp(m, "UTF8_STRING")) return 15;
    if (!strcmp(m, "text/plain")) return 12;
    if (!strcmp(m, "STRING")) return 10;
    return 0;
}

static void offer_mime(void *data, struct zwlr_data_control_offer_v1 *o, const char *mime) {
    struct offer *info = data;
    if (strcmp(mime, "x-kde-passwordManagerHint") == 0) info->secret = 1;
    int p = mime_prio(mime);
    if (p > info->best_prio) {
        info->best_prio = p;
        strncpy(info->mime, mime, 127);
        info->mime[127] = '\0';
    }
}
static const struct zwlr_data_control_offer_v1_listener offer_listener = { .offer = offer_mime };
static void dev_offer(void *d, struct zwlr_data_control_device_v1 *dev, struct zwlr_data_control_offer_v1 *o) {
    zwlr_data_control_offer_v1_add_listener(o, &offer_listener, calloc(1, sizeof(struct offer)));
}
static void dev_selection(void *d, struct zwlr_data_control_device_v1 *dev, struct zwlr_data_control_offer_v1 *o) { selection = o; }
static void dev_finished(void *d, struct zwlr_data_control_device_v1 *dev) {}
static void dev_primary(void *d, struct zwlr_data_control_device_v1 *dev, struct zwlr_data_control_offer_v1 *o) {}
static const struct zwlr_data_control_device_v1_listener dev_listener = { dev_offer, dev_selection, dev_finished, dev_primary };
static void reg_global(void *d, struct wl_registry *r, uint32_t name, const char *iface, uint32_t ver) {
    if (!strcmp(iface, zwlr_data_control_manager_v1_interface.name)) mgr = wl_registry_bind(r, name, &zwlr_data_control_manager_v1_interface, ver < 2 ? ver : 2);
    else if (!strcmp(iface, wl_seat_interface.name) && !seat) seat = wl_registry_bind(r, name, &wl_seat_interface, 1);
}
static void reg_remove(void *d, struct wl_registry *r, uint32_t name) {}
static const struct wl_registry_listener reg_listener = { reg_global, reg_remove };

int main(void) {
    struct wl_display *dpy = wl_display_connect(NULL);
    if (!dpy) return 1;
    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(dpy);
    if (!mgr || !seat) return 2;
    struct zwlr_data_control_device_v1 *dev = zwlr_data_control_manager_v1_get_data_device(mgr, seat);
    zwlr_data_control_device_v1_add_listener(dev, &dev_listener, NULL);
    wl_display_roundtrip(dpy);
    wl_display_roundtrip(dpy);
    if (!selection) return 0;
    struct offer *info = zwlr_data_control_offer_v1_get_user_data(selection);
    if (info && info->secret) return 4;
    if (!info || info->best_prio == 0) return 0;
    int fds[2];
    if (pipe(fds) < 0) return 3;
    zwlr_data_control_offer_v1_receive(selection, info->mime, fds[1]);
    wl_display_flush(dpy);
    close(fds[1]);
    fprintf(stdout, "MIME:%s\n", info->mime);
    char buf[8192];
    ssize_t n;
    size_t total = 0;
    while ((n = read(fds[0], buf, sizeof buf)) > 0) {
        fwrite(buf, 1, n, stdout);
        total += (size_t)n;
        if (total > 22 * 1024 * 1024) break;
    }
    return 0;
}
"""

_WLR_COPY_SRC = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <signal.h>
#include <wayland-client.h>
#include "wlr-dc.h"

static struct zwlr_data_control_manager_v1 *mgr;
static struct wl_seat *seat;
static char *g_buf = NULL;
static size_t g_len = 0;
static volatile int g_running = 1;

static void src_send(void *d, struct zwlr_data_control_source_v1 *s, const char *mime, int32_t fd) {
    size_t off = 0;
    while (off < g_len) {
        ssize_t w = write(fd, g_buf + off, g_len - off);
        if (w <= 0) break;
        off += (size_t)w;
    }
    close(fd);
}
static void src_cancelled(void *d, struct zwlr_data_control_source_v1 *s) {
    zwlr_data_control_source_v1_destroy(s);
    g_running = 0;
}
static const struct zwlr_data_control_source_v1_listener src_listener = { src_send, src_cancelled };

static void reg_global(void *d, struct wl_registry *r, uint32_t name, const char *iface, uint32_t ver) {
    if (!strcmp(iface, zwlr_data_control_manager_v1_interface.name)) mgr = wl_registry_bind(r, name, &zwlr_data_control_manager_v1_interface, ver < 2 ? ver : 2);
    else if (!strcmp(iface, wl_seat_interface.name) && !seat) seat = wl_registry_bind(r, name, &wl_seat_interface, 1);
}
static void reg_remove(void *d, struct wl_registry *r, uint32_t name) {}
static const struct wl_registry_listener reg_listener = { reg_global, reg_remove };

int main(int argc, char **argv) {
    if (argc < 3) return 1;
    signal(SIGPIPE, SIG_IGN);
    const char *mime = argv[1];
    FILE *fp = fopen(argv[2], "rb");
    if (!fp) return 2;
    fseek(fp, 0, SEEK_END);
    long sz = ftell(fp);
    if (sz <= 0 || sz > 25 * 1024 * 1024) { fclose(fp); return 3; }
    fseek(fp, 0, SEEK_SET);
    g_buf = malloc((size_t)sz);
    if (!g_buf) { fclose(fp); return 4; }
    g_len = fread(g_buf, 1, (size_t)sz, fp);
    fclose(fp);

    struct wl_display *dpy = wl_display_connect(NULL);
    if (!dpy) return 5;
    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(dpy);
    if (!mgr || !seat) return 6;

    struct zwlr_data_control_device_v1 *dev = zwlr_data_control_manager_v1_get_data_device(mgr, seat);
    struct zwlr_data_control_source_v1 *src = zwlr_data_control_manager_v1_create_data_source(mgr);
    zwlr_data_control_source_v1_add_listener(src, &src_listener, NULL);
    zwlr_data_control_source_v1_offer(src, mime);
    if (!strcmp(mime, "text/uri-list")) {
        zwlr_data_control_source_v1_offer(src, "text/plain;charset=utf-8");
        zwlr_data_control_source_v1_offer(src, "text/plain");
    } else if (!strcmp(mime, "text/plain;charset=utf-8")) {
        zwlr_data_control_source_v1_offer(src, "UTF8_STRING");
        zwlr_data_control_source_v1_offer(src, "text/plain");
        zwlr_data_control_source_v1_offer(src, "STRING");
    }
    zwlr_data_control_device_v1_set_selection(dev, src);
    wl_display_flush(dpy);

    while (g_running && wl_display_dispatch(dpy) != -1) {}
    wl_display_disconnect(dpy);
    return 0;
}
"""


# Packaged builds ship the helpers precompiled here (see packaging/aur/PKGBUILD), so a normal
# install never needs gcc at runtime; the runtime build below is only the fallback for checkouts.
SYSTEM_HELPER_DIR = Path("/usr/lib/hyprlink-desktop")
_WLR_PROTOCOL_XML = (
    Path("/usr/share/wlr-protocols/unstable/wlr-data-control-unstable-v1.xml"),
    Path("/usr/share/qt6/wayland/protocols/wlr-data-control/wlr-data-control-unstable-v1.xml"),
)


def helper_filename(name: str, src: str) -> str:
    """Helper file name; the source hash in it ties every binary to the exact C code it runs."""
    return f"{name}-{hashlib.sha256(src.encode('utf-8')).hexdigest()[:12]}"


def _trusted_system_helper(path: Path) -> bool:
    """A packaged helper must be a regular root-owned file nobody else can rewrite."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o022) and os.access(path, os.X_OK)


def compile_wlr_helper(name: str, src: str, out_dir: Path) -> Path | None:
    """Compiles one wlr-data-control helper into `out_dir` (atomically); None if tools are missing."""
    xml = next((p for p in _WLR_PROTOCOL_XML if p.exists()), None)
    if not xml or not shutil.which("wayland-scanner") or not shutil.which("gcc"):
        return None
    binary = out_dir / helper_filename(name, src)
    build = Path(qc.private_dir(out_dir / f".build-{name}-{os.getpid()}-{secrets.token_hex(3)}"))
    try:
        subprocess.run(["wayland-scanner", "client-header", str(xml), str(build / "wlr-dc.h")], check=True, timeout=5)
        subprocess.run(["wayland-scanner", "private-code", str(xml), str(build / "wlr-dc.c")], check=True, timeout=5)
        (build / "main.c").write_text(src, encoding="utf-8")
        tmp_bin = build / f"{name}.bin"
        subprocess.run(
            ["gcc", "-O2", str(build / "main.c"), str(build / "wlr-dc.c"), "-lwayland-client", "-o", str(tmp_bin)],
            check=True,
            timeout=20,
        )
        # Packaged helpers are world-executable system files; runtime-built ones stay private.
        os.chmod(tmp_bin, 0o700 if out_dir == config.runtime_dir() else 0o755)
        os.replace(tmp_bin, binary)
        return binary
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(build, ignore_errors=True)


def _build_wlr_tool(name: str, src: str) -> str | None:
    packaged = SYSTEM_HELPER_DIR / helper_filename(name, src)
    if _trusted_system_helper(packaged):
        return str(packaged)
    # The source hash is part of the cached name, so an updated helper (e.g. a security fix in
    # the C code) is rebuilt instead of reusing a stale binary from the tmpfs runtime dir.
    binary = qc.runtime_path(helper_filename(name, src))
    if binary.exists():
        return str(binary)
    with _WLR_BUILD_LOCK:
        if binary.exists():
            return str(binary)
        built = compile_wlr_helper(name, src, config.runtime_dir())
        return str(built) if built else None


def build_packaged_helpers(out_dir: Path) -> list[Path]:
    """Build-time entry point for distro packages: compiles every helper into `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    built = []
    for name, src in (("wl-clip-read2", _WLR_PASTE_SRC), ("wl-clip-write2", _WLR_COPY_SRC)):
        path = compile_wlr_helper(name, src, out_dir)
        if path is None:
            raise RuntimeError(f"could not build {name}: needs gcc, wayland-scanner and the wlr-data-control XML")
        built.append(path)
    return built


def _clip_reader() -> str | None:
    return _build_wlr_tool("wl-clip-read2", _WLR_PASTE_SRC)


def _clip_writer() -> str | None:
    return _build_wlr_tool("wl-clip-write2", _WLR_COPY_SRC)


def _clip_media_dir() -> Path:
    return qc.private_dir(config.runtime_dir() / "clip-media")


def _clip_history_path() -> Path:
    return qc.runtime_path("clipboard.json")


def _pins_path() -> Path:
    """Pinned entries are kept until they are unpinned. Everything else is gone with the next start of the PC."""
    return qc.data_path("clipboard-pinned.json")


def _pin_media_dir() -> Path:
    return qc.private_dir(config.data_dir() / "clipboard-pinned")


def clipboard_seq() -> int:
    return _CLIP_SEQ


def _entries(path: Path) -> list[dict]:
    items = qc.read_json(path, [])
    if not isinstance(items, list):
        return []
    return [e for e in items if isinstance(e, dict) and (isinstance(e.get("text"), str) or e.get("media_id"))]


def _still_there(entry: dict) -> bool:
    """Only the newest pictures are kept. An entry without its file is of no use."""
    path = str(entry.get("path") or "")
    return not path or Path(path).parent != _clip_media_dir() or Path(path).is_file()


def clipboard_history() -> list[dict]:
    pinned = _entries(_pins_path())
    known = {e.get("id") for e in pinned}
    return (pinned + [e for e in _entries(_clip_history_path()) if e.get("id") not in known and _still_there(e)])[:CLIP_LIMIT]


def _save_history(items: list[dict]) -> list[dict]:
    pinned = [x for x in items if x.get("pinned")]
    for entry in pinned:
        _set_pinned(entry, True)  # pinned by a version that left the file where it was
    if pinned != _entries(_pins_path()):
        qc.write_json(_pins_path(), pinned)
    items = (pinned + [x for x in items if not x.get("pinned")])[:CLIP_LIMIT]
    qc.write_json(_clip_history_path(), items[len(pinned):])
    return items


def _set_pinned(entry: dict, pinned: bool) -> None:
    """The file goes along: into the data folder when pinned, back when unpinned."""
    entry["pinned"] = pinned
    path, target = Path(str(entry.get("path") or "")), _pin_media_dir() if pinned else _clip_media_dir()
    if path.parent != (_clip_media_dir() if pinned else _pin_media_dir()):
        return  # text, or a file of the user that stays where it is
    try:
        qc.write_bytes(target / path.name, path.read_bytes(), mode=0o600)
        entry["path"] = str(target / path.name)
        if not pinned:
            path.unlink()
    except OSError as exc:
        logger.warning("Clipboard file could not be moved: %s", exc)


def record_clipboard(
    text: str = "",
    *,
    kind: str = "text",
    mime: str = "text/plain",
    filename: str = "",
    media_id: str = "",
    size: int = 0,
    path: str = "",
) -> list[dict]:
    if kind == "text":
        value = (text or "").strip()
        if not value:
            return clipboard_history()
        entry_id = hashlib.sha256(value.encode()).hexdigest()[:12]
        entry = {"id": entry_id, "kind": "text", "mime": "text/plain", "text": value[:4000], "time": time.strftime("%H:%M")}
    else:
        if not media_id:
            return clipboard_history()
        entry_id = media_id[:12]
        label = filename or ("Image" if kind == "image" else "File")
        entry = {
            "id": entry_id,
            "kind": kind,
            "mime": mime,
            "filename": label,
            "media_id": media_id,
            "size": size,
            "path": path,
            "text": label,
            "time": time.strftime("%H:%M"),
        }
    with _CLIP_LOCK:
        items = clipboard_history()
        old = next((x for x in items if x.get("id") == entry_id), None)
        entry["pinned"] = bool(old and old.get("pinned"))
        if entry["pinned"] and old.get("path"):
            entry["path"] = old["path"]
        return _save_history([entry] + [x for x in items if x.get("id") != entry_id])


def clipboard_action(action: str, entry_id: str = "") -> list[dict]:
    with _CLIP_LOCK:
        items = clipboard_history()
        if action == "pin":
            for x in items:
                if x.get("id") == entry_id:
                    _set_pinned(x, not x.get("pinned"))
        elif action == "delete":
            for x in items:
                if x.get("id") == entry_id and Path(str(x.get("path") or "")).parent == _pin_media_dir():
                    Path(x["path"]).unlink(missing_ok=True)
            items = [x for x in items if x.get("id") != entry_id]
        elif action == "clear":
            items = [x for x in items if x.get("pinned")]
        return _save_history(items)


def _store_clip_media(data: bytes, mime: str, filename: str = "") -> tuple[str, Path]:
    media_id = hashlib.sha256(data).hexdigest()[:16]
    clean_mime = sanitize_mime(mime)
    raw_ext = Path(qc.sanitize_filename(filename, "file.bin")).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,10}", raw_ext):
        raw_ext = ".bin"
    ext = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }.get(clean_mime, raw_ext)
    mdir = _clip_media_dir()
    # The small text files that hand something over to another program do not count as pictures.
    existing = sorted(mdir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    helpers = [p for p in existing if p.name.startswith(("txt_", "uri_"))]
    for stale in [p for p in existing if p not in helpers][15:] + helpers[2:]:
        stale.unlink(missing_ok=True)
    dest = mdir / f"{media_id}{ext}"
    if not dest.exists():
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(dest, flags, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except FileExistsError:
            pass
    return media_id, dest


def _path_allowed_for_clip_media(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved.is_relative_to(_clip_media_dir().resolve()) or resolved.is_relative_to(_pin_media_dir().resolve()):
        return True
    from .system.files import safe_user_path

    return safe_user_path(str(resolved)) is not None


def clipboard_media_meta(media_id: str) -> tuple[Path, str, str, str] | None:
    """Returns (path, sanitized_mime, filename, kind) after enforcing path safety."""
    mid = re.sub(r"[^0-9a-fA-F]", "", media_id or "")
    if not mid:
        return None
    for entry in clipboard_history():
        if entry.get("media_id") == mid:
            raw_p = str(entry.get("path") or "")
            if not raw_p:
                continue
            p = Path(raw_p)
            if p.is_file() and _path_allowed_for_clip_media(p) and p.stat().st_size <= CLIP_MEDIA_MAX:
                mime = sanitize_mime(str(entry.get("mime") or "application/octet-stream"))
                kind = str(entry.get("kind") or ("image" if mime in _INLINE_IMAGE_MIMES else "file"))
                return p, mime, str(entry.get("filename") or p.name), kind
    for p in _clip_media_dir().glob(f"{mid}.*"):
        if p.is_file() and p.stat().st_size <= CLIP_MEDIA_MAX:
            mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}.get(
                p.suffix.lower(), "application/octet-stream"
            )
            kind = "image" if mime in _INLINE_IMAGE_MIMES else "file"
            return p, mime, f"clipboard{p.suffix}", kind
    return None


def clipboard_media_file(media_id: str) -> tuple[Path, str, str] | None:
    meta = clipboard_media_meta(media_id)
    if not meta:
        return None
    p, mime, name, _ = meta
    return p, mime, name


def _secret_path() -> Path:
    return qc.runtime_path("clipboard-secret.json")


def _digest(text: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}{text}".encode()).hexdigest()


def _remember_secret(text: str) -> None:
    """The service has to know a one-time code again after a restart, while it is still in the clipboard."""
    salt = secrets.token_hex(16)
    qc.write_json(_secret_path(), {"salt": salt, "digest": _digest(text, salt)})


def _is_secret(text: str) -> bool:
    known = qc.read_json(_secret_path(), {})
    return isinstance(known, dict) and bool(known.get("digest")) and _digest(text, str(known.get("salt"))) == known["digest"]


def _copied_file(path: Path) -> tuple[str, dict]:
    st = path.stat()
    sig = f"file:{path}:{st.st_mtime_ns}:{st.st_size}"
    mime = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
        ".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown",
        ".mp4": "video/mp4", ".mp3": "audio/mpeg", ".zip": "application/zip",
    }.get(path.suffix.lower(), "application/octet-stream")
    return sig, {
        "kind": "image" if mime.startswith("image/") else "file",
        "mime": mime,
        "filename": path.name,
        "media_id": hashlib.sha256(sig.encode()).hexdigest()[:16],
        "size": st.st_size,
        "path": str(path),
        "text": "",
    }


def select_clipboard_entry(entry_id: str) -> bool:
    """Puts an entry of the history back into the clipboard, pictures and files as such."""
    entry = next((e for e in clipboard_history() if e.get("id") == entry_id), None)
    if entry is None:
        return False
    if entry.get("kind", "text") == "text":
        write_clipboard(entry["text"])
        return True
    found = clipboard_media_meta(str(entry.get("media_id") or ""))
    if not found:
        return False
    path, mime, name, _kind = found
    return bool(write_clipboard_media(path.read_bytes(), mime, name, source="desktop").get("ok"))


def read_clipboard_item() -> dict:
    """Reads current desktop clipboard (text, image, or copied file) and updates live sync state."""
    global _CLIP_LAST, _CLIP_LAST_SIG, _CLIP_SEQ, _CLIP_SOURCE, _CLIP_ITEM
    reader = _clip_reader()
    mime = ""
    raw = b""
    # True only once the offered MIME types were actually inspected and contain no
    # password-manager hint. The Qt fallback hook below cannot see MIME types, so it may run
    # only after such a positive check (fail closed if neither reader nor wl-paste could tell).
    no_secret_hint = False
    if reader:
        try:
            res = subprocess.run([reader], capture_output=True, timeout=2.5, env=qc.wayland_env())
            if res.returncode == 4:
                return {"kind": "text", "text": "", "mime": "text/plain"}
            if res.returncode == 0:
                no_secret_hint = True
            if res.returncode == 0 and res.stdout.startswith(b"MIME:"):
                nl = res.stdout.find(b"\n")
                if nl > 5:
                    mime = res.stdout[5:nl].decode("ascii", errors="ignore").strip()
                    raw = res.stdout[nl + 1:]
        except (OSError, subprocess.SubprocessError):
            pass

    if not raw and shutil.which("wl-paste"):
        types_res = qc.run(["wl-paste", "--list-types"], timeout=1.5)
        if types_res and types_res.returncode == 0:
            offered = {ln.strip() for ln in types_res.stdout.splitlines() if ln.strip()}
            if "x-kde-passwordManagerHint" in offered:
                return {"kind": "text", "text": "", "mime": "text/plain"}
            no_secret_hint = True
        res = qc.run(["wl-paste", "--no-newline"], timeout=2.0)
        if res and res.returncode == 0 and res.stdout:
            mime = "text/plain"
            raw = res.stdout.encode("utf-8")

    if mime == "text/uri-list" and raw:
        from .system.files import safe_user_path

        uris = [ln.strip() for ln in raw.decode("utf-8", errors="ignore").splitlines() if ln.strip() and not ln.startswith("#")]
        copied = []
        for u in uris:
            cand = safe_user_path(urllib.parse.unquote(u[7:])) if u.startswith("file://") else None
            if cand is not None and cand.is_file() and cand.stat().st_size <= CLIP_MEDIA_MAX:
                copied.append(_copied_file(cand))
            if len(copied) == _COPIED_FILES_MAX:
                break
        if copied:
            sig = "|".join(sig for sig, _ in copied)
            item = copied[0][1]
            if sig != _CLIP_LAST_SIG:
                _CLIP_LAST_SIG = sig
                _CLIP_SEQ += 1
                _CLIP_SOURCE = "desktop"
                _CLIP_ITEM = item
                # The phone gets the first one by itself and finds the others in the list.
                for _, one in reversed(copied):
                    record_clipboard(**{k: v for k, v in one.items() if k != "text"})
                events.CHANGES.notify()
            return item

    if mime.startswith("image/") and raw and len(raw) <= CLIP_MEDIA_MAX:
        media_id, dest = _store_clip_media(raw, mime)
        sig = f"img:{media_id}"
        item = {
            "kind": "image",
            "mime": mime,
            "filename": f"clipboard{dest.suffix}",
            "media_id": media_id,
            "size": len(raw),
            "path": str(dest),
            "text": "",
        }
        if sig != _CLIP_LAST_SIG:
            _CLIP_LAST_SIG = sig
            _CLIP_SEQ += 1
            _CLIP_SOURCE = "desktop"
            _CLIP_ITEM = item
            record_clipboard(kind="image", mime=mime, filename=item["filename"], media_id=media_id, size=len(raw), path=str(dest))
            events.CHANGES.notify()
        return item

    text = raw.decode("utf-8", errors="replace") if raw else ""
    if not text and no_secret_hint:
        hook = config.clipboard_get_hook()
        if hook:
            res = qc.run(hook, timeout=2.0)
            if res and res.returncode == 0:
                qt_text = res.stdout[:-1] if res.stdout.endswith("\n") else res.stdout
                if qt_text:
                    text = qt_text
    if text and not _is_secret(text):
        sig = f"text:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
        item = {"kind": "text", "mime": "text/plain", "text": text}
        if sig != _CLIP_LAST_SIG:
            _CLIP_LAST = text
            _CLIP_LAST_SIG = sig
            _CLIP_SEQ += 1
            _CLIP_SOURCE = "desktop"
            _CLIP_ITEM = item
            record_clipboard(text)
            events.CHANGES.notify()
        return item
    return {"kind": "text", "mime": "text/plain", "text": ""}


def read_clipboard() -> str:
    item = read_clipboard_item()
    return str(item.get("text") or "") if item.get("kind") == "text" else ""


def _stop_clip_writer() -> None:
    global _CLIP_WRITER_PROC
    if _CLIP_WRITER_PROC is not None:
        proc = _CLIP_WRITER_PROC
        _CLIP_WRITER_PROC = None
        try:
            proc.terminate()
            proc.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
                proc.wait(timeout=0.5)
            except (OSError, subprocess.SubprocessError):
                pass


def write_clipboard(text: str, *, source: str = "desktop", record_history: bool = True) -> None:
    global _CLIP_LAST, _CLIP_LAST_SIG, _CLIP_SEQ, _CLIP_SOURCE, _CLIP_ITEM, _CLIP_WRITER_PROC
    if not text:
        return
    _stop_clip_writer()
    sig = f"text:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
    if record_history:
        if _is_secret(text):
            _secret_path().unlink(missing_ok=True)
        _CLIP_LAST = text
        _CLIP_LAST_SIG = sig
        _CLIP_SEQ += 1
        _CLIP_SOURCE = source
        _CLIP_ITEM = {"kind": "text", "mime": "text/plain", "text": text}
        record_clipboard(text)
        events.CHANGES.notify()
    else:
        # A one-time code: neither the watcher nor a phone that asks for the clipboard gets to see it.
        _remember_secret(text)

    wrote = False
    hook = config.clipboard_set_hook()
    if hook:
        res = qc.run(hook, input=text, timeout=2.5)
        wrote = bool(res and res.returncode == 0)
    if shutil.which("wl-copy"):
        # The hint keeps the code out of other clipboard managers; older versions of wl-copy do not have it.
        hinted = None if record_history else qc.run(["wl-copy", "--sensitive"], input=text, timeout=2.5)
        if not hinted or hinted.returncode != 0:
            qc.run(["wl-copy"], input=text, timeout=2.5)
        wrote = True
    if not wrote:
        writer = _clip_writer()
        if writer:
            txt_file = _clip_media_dir() / f"txt_{secrets.token_hex(4)}.txt"
            qc.write_text(txt_file, text, mode=0o600)
            _CLIP_WRITER_PROC = subprocess.Popen(
                [writer, "text/plain;charset=utf-8", str(txt_file)],
                env=qc.wayland_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )


def write_clipboard_media(data: bytes, mime: str, filename: str = "", *, source: str = "phone", save_file_cb=None) -> dict:
    """Sets an image or file into the Wayland clipboard via wlr-data-control (stored privately in clip-media)."""
    global _CLIP_LAST_SIG, _CLIP_SEQ, _CLIP_SOURCE, _CLIP_ITEM, _CLIP_WRITER_PROC
    if not data or len(data) > CLIP_MEDIA_MAX:
        return {"ok": False, "error": tr("The file is empty or larger than 20 MB")}
    mime = sanitize_mime(mime)
    is_image = mime in _INLINE_IMAGE_MIMES
    if is_image:
        media_id, dest = _store_clip_media(data, mime, filename)
        offer_mime = mime
        offer_path = dest
        kind = "image"
        saved_name = qc.sanitize_filename(filename, dest.name) if filename else dest.name
        sig = f"img:{media_id}"
    else:
        # Store non-image clipboard media in private 0700/0600 clip-media (never write into shared_dir)
        media_id, dest = _store_clip_media(data, mime, filename)
        uri_file = _clip_media_dir() / f"uri_{secrets.token_hex(4)}.txt"
        qc.write_text(uri_file, f"file://{urllib.parse.quote(str(dest))}\r\n", mode=0o600)
        offer_mime = "text/uri-list"
        offer_path = uri_file
        kind = "file"
        saved_name = qc.sanitize_filename(filename, dest.name) if filename else dest.name
        sig = f"file:{dest}:{dest.stat().st_mtime_ns}:{dest.stat().st_size}"

    _stop_clip_writer()
    writer = _clip_writer()
    if writer:
        _CLIP_WRITER_PROC = subprocess.Popen(
            [writer, offer_mime, str(offer_path)],
            env=qc.wayland_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    elif shutil.which("wl-copy"):
        with offer_path.open("rb") as fh:
            _CLIP_WRITER_PROC = subprocess.Popen(
                ["wl-copy", "--type", offer_mime],
                stdin=fh,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=qc.wayland_env(),
                start_new_session=True,
            )

    item = {
        "kind": kind,
        "mime": mime,
        "filename": saved_name,
        "media_id": media_id,
        "size": len(data),
        "path": str(dest),
        "text": "",
    }
    _CLIP_LAST_SIG = sig
    _CLIP_SEQ += 1
    _CLIP_SOURCE = source
    _CLIP_ITEM = item
    record_clipboard(kind=kind, mime=mime, filename=saved_name, media_id=media_id, size=len(data), path=str(dest))
    events.CHANGES.notify()
    return {"ok": True, "item": item}


def clipboard_live_state() -> dict:
    item = dict(_CLIP_ITEM)
    if item.get("kind") == "text":
        item["text"] = str(item.get("text") or "")[:4000]
    else:
        item.pop("path", None)
    return {"seq": _CLIP_SEQ, "source": _CLIP_SOURCE, **item}


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "--build-helpers":
        for helper in build_packaged_helpers(Path(sys.argv[2])):
            print(helper.name)
    else:
        sys.exit("usage: python -m hyprlink_desktop.clipboard --build-helpers OUT_DIR")
