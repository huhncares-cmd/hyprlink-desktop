"""Phone presence, Wireless ADB, scrcpy mirroring, file push, and pairing notifications."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import secrets
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from .. import clipboard as clip
from .. import common as qc
from .. import config
from .. import events
from .. import security as sec
from .. import session_bus
from ..i18n import tr, tr_pc
from .uinput import UINPUT_SETUP_CMD, uinput_status

logger = logging.getLogger(__name__)
_PHONE_LOCK = threading.Lock()
_ADB_CONNECT_LOCK = threading.Lock()
_ADB_PAUSE_MIN, _ADB_PAUSE_MAX = 25.0, 600.0
_ADB_TRIES: dict = {"ip": "", "asked": 0.0, "next": 0.0, "pause": _ADB_PAUSE_MIN}
_ANDROID_PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def _phone_path() -> Path:
    return qc.runtime_path("phone-state.json")


def _phone_state() -> dict:
    data = qc.read_json(_phone_path(), {})
    return data if isinstance(data, dict) else {}


_APP_VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")


def update_phone(
    ip: str = "",
    name: str = "",
    battery: int | None = None,
    charging: bool | None = None,
    *,
    device_id: str = "",
    app_version: str = "",
    file_stream: bool | None = None,
) -> None:
    with _PHONE_LOCK:
        st = _phone_state()
        if ip and not ip.startswith("127."):
            st["ip"] = ip
        if name:
            st["name"] = name[:60]
        if battery is not None and 0 <= battery <= 100:
            st["battery"] = battery
        if charging is not None:
            st["charging"] = charging
        if device_id and device_id != "__local__":
            st["last_device"] = device_id
        # HyprLink app version per paired device (strict x.y.z only), for the compatibility check.
        if device_id and device_id != "__local__" and _APP_VERSION_RE.match(app_version or ""):
            versions = st.get("app_versions") if isinstance(st.get("app_versions"), dict) else {}
            if file_stream is None:  # only /live tells
                file_stream = bool((versions.get(device_id) or {}).get("file_stream"))
            versions[device_id] = {"version": app_version, "seen": int(time.time()), "file_stream": file_stream}
            # Bounded: keep the 8 most recently seen devices.
            st["app_versions"] = dict(sorted(versions.items(), key=lambda kv: -int(kv[1].get("seen", 0)))[:8])
        st["last_seen"] = int(time.time())
        qc.write_json(_phone_path(), st)


def phone_app_versions() -> dict:
    """{device_id: {"version", "seen"}} as reported by the paired phones."""
    with _PHONE_LOCK:
        versions = _phone_state().get("app_versions")
    return versions if isinstance(versions, dict) else {}


def _target_device() -> str:
    """The paired phone that desktop pushes are meant for ("" if none is paired).

    With several phones this is the one that was in contact last, which is also the one shown
    in the UI. Pushes are addressed to it, so no other phone can pick them up first.
    """
    paired = [d["device_id"] for d in sec.list_devices()]
    if len(paired) < 2:
        return paired[0] if paired else ""
    last = str(_phone_state().get("last_device") or "")
    if last in paired:
        return last
    return max(sec.list_devices(), key=lambda d: int(d.get("last_used") or 0))["device_id"]


# Released apps take one value per kind and poll, so everything behind the first one waits its turn.
_PUSH_LIMIT = 50
_RECENT_S = 45  # a connected app is heard of every 20 seconds, also while it waits
_FILE_TTL = 12 * 3600
_FILE_TRIES = 3
_FILE_RETRY_S = 60.0
_FILES_RUNNING: set[str] = set()  # ids that are being downloaded right now


def _waiting(st: dict, key: str) -> list:
    value = st.get(key)
    return value if isinstance(value, list) else [value] if value else []


def _queue_push(key: str, value) -> None:
    with _PHONE_LOCK:
        st = _phone_state()
        # Ringing once is enough, however often it was asked for.
        st[key] = [value] if key.startswith("pending_ping") else [*_waiting(st, key), value][-_PUSH_LIMIT:]
        qc.write_json(_phone_path(), st)
    events.CHANGES.notify()


def _file_is_busy(item: dict, share: dict, now: float) -> bool:
    return item["id"] in _FILES_RUNNING or now - float(share.get("announced") or 0) < _FILE_RETRY_S


def _next_file(st: dict, key: str) -> dict | None:
    """The next file to announce. It stays queued until it was downloaded, and is announced again if that failed."""
    now = time.time()
    shares = st.get("shared_files") if isinstance(st.get("shared_files"), dict) else {}
    left, found = [], None
    for item in _waiting(st, key):
        share = shares.get(item.get("id")) if isinstance(item, dict) else None
        if not share or share.get("expires", 0) < now:
            continue
        busy = _file_is_busy(item, share, now)
        if not busy and share.get("tries", 0) >= _FILE_TRIES:
            continue
        left.append(item)
        if found is None and not busy:
            found = item
            share.update(announced=now, tries=int(share.get("tries", 0)) + 1)
    st[key] = left
    return found


def _take_next(st: dict, key: str):
    if key.startswith("pending_file"):
        return _next_file(st, key)
    waiting = _waiting(st, key)
    if not waiting:
        return None
    st[key] = waiting[1:]
    return waiting[0]


_PUSH_KEYS = (
    "pending_clipboard",
    "pending_ping",
    "pending_file",
    "pending_reply",
    "pending_notif_action",
    "pending_dismiss",
)


def take_pending_pushes(allowed_keys: set[str] | frozenset[str] | None = None, *, device_id: str = "") -> dict:
    """Pops queued desktop pushes for one phone.

    Pushes are queued as `<key>@<device_id>` so they only reach the phone they are meant for;
    un-suffixed keys go to whichever phone polls.
    """
    keys = _PUSH_KEYS if allowed_keys is None else tuple(k for k in _PUSH_KEYS if k in allowed_keys)
    if not keys:
        return {}
    with _PHONE_LOCK:
        st = _phone_state()
        queues = [q for k in keys for q in ((f"{k}@{device_id}", k) if device_id else (k,)) if st.get(q)]
        pushes: dict = {}
        for queue in queues:
            kind = queue.partition("@")[0]
            if kind not in pushes and (value := _take_next(st, queue)):
                pushes[kind] = value
        if queues:
            for queue in queues:
                if not st.get(queue):
                    st.pop(queue, None)
            qc.write_json(_phone_path(), st)
        return pushes


def pushes_waiting(allowed_keys: set[str] | frozenset[str], *, device_id: str = "") -> str:
    """A short name for what take_pending_pushes() would hand over now, "" for nothing. Takes nothing out."""
    now = time.time()
    with _PHONE_LOCK:
        st = _phone_state()
    shares = st.get("shared_files") if isinstance(st.get("shared_files"), dict) else {}
    ready = []
    for key in _PUSH_KEYS:
        if key not in allowed_keys:
            continue
        for item in [i for queue in ((f"{key}@{device_id}", key) if device_id else (key,)) for i in _waiting(st, queue)]:
            if key == "pending_file":
                share = shares.get(item.get("id")) if isinstance(item, dict) else None
                if not share or share.get("expires", 0) < now or share.get("tries", 0) >= _FILE_TRIES or _file_is_busy(item, share, now):
                    continue
                item = [item["id"], share.get("tries", 0)]
            ready.append([key, item])
    return hashlib.sha256(json.dumps(ready, sort_keys=True, default=str).encode()).hexdigest()[:12] if ready else ""


def pushed_file(file_id: str) -> Path | None:
    shares = _phone_state().get("shared_files", {})
    entry = shares.get(file_id) if isinstance(shares, dict) else None
    if not entry or entry.get("expires", 0) < time.time():
        return None
    path = Path(entry["path"])
    return path if path.is_file() else None


@contextlib.contextmanager
def pushed_file_transfer(file_id: str):
    """Around the download of a queued file: only one that went through takes it out of the queue."""
    transfer = SimpleNamespace(done=False)
    with _PHONE_LOCK:
        _FILES_RUNNING.add(file_id)
    try:
        yield transfer
    finally:
        with _PHONE_LOCK:
            _FILES_RUNNING.discard(file_id)
            st = _phone_state()
            for key in [k for k in st if k.startswith("pending_file")]:
                st[key] = [i for i in _waiting(st, key) if not (transfer.done and i.get("id") == file_id)]
            qc.write_json(_phone_path(), st)


def _adb_cache_path() -> Path:
    return qc.runtime_path("adb-battery.json")


def _adb_ports_path() -> Path:
    return qc.runtime_path("adb-ports.json")


def _remember_adb_endpoint(ip: str, port: str) -> None:
    if not ip or not port:
        return
    ports = qc.read_json(_adb_ports_path(), {})
    if not isinstance(ports, dict):
        ports = {}
    if ports.get(ip) != port:
        ports[ip] = port
        qc.write_json(_adb_ports_path(), ports)


def _pick_adb_device(lines: list[str]) -> dict:
    """The attached ADB device that is the paired phone; `ambiguous` if several are attached and none matches."""
    found: list[dict] = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            model = next((p.split(":", 1)[1].replace("_", " ") for p in parts[2:] if p.startswith("model:")), "")
            found.append({"serial": parts[0], "name": model or "Android"})
    if len(found) < 2:
        return found[0] if found else {}
    st = _phone_state()
    ip, name = str(st.get("ip") or ""), str(st.get("name") or "").casefold()
    for info in found:
        if ip and info["serial"].startswith(f"{ip}:"):
            return info
    same_model = [info for info in found if name and info["name"].casefold() == name]
    return same_model[0] if len(same_model) == 1 else {**found[0], "ambiguous": True}


def _adb_device(include_battery: bool = True) -> dict:
    res = qc.run(["adb", "devices", "-l"], timeout=1.2)
    info = _pick_adb_device(res.stdout.splitlines()[1:] if res else [])
    if not info:
        return {}
    serial = info["serial"]
    if re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", serial):
        ip, port = serial.split(":", 1)
        info["ip"] = ip
        _remember_adb_endpoint(ip, port)
    if include_battery:
        cached = qc.read_json(_adb_cache_path(), {})
        if isinstance(cached, dict) and cached.get("serial") == serial and time.time() - float(cached.get("ts") or 0) < 20:
            info["battery"] = cached.get("battery")
            info["charging"] = cached.get("charging")
        else:
            bat = qc.run(["adb", "-s", serial, "shell", "dumpsys", "battery"], timeout=2.0)
            if bat and bat.returncode == 0:
                level = re.search(r"level:\s*(\d+)", bat.stdout)
                info["battery"] = int(level.group(1)) if level else None
                info["charging"] = bool(re.search(r"(AC|USB|Wireless) powered: true", bat.stdout))
                qc.write_json(_adb_cache_path(), {
                    "serial": serial,
                    "battery": info["battery"],
                    "charging": info["charging"],
                    "ts": time.time(),
                })
    return info


def _connect_wireless_adb_sync(phone_ip: str = "") -> str:
    if not shutil.which("adb"):
        return ""
    dev_res = qc.run(["adb", "devices"], timeout=1.5)
    for line in (dev_res.stdout.splitlines()[1:] if dev_res else []):
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "offline" and ":" in parts[0]:
            qc.run(["adb", "disconnect", parts[0]], timeout=1.5)
    existing = _adb_device(include_battery=False)
    if existing.get("serial") and not existing.get("ambiguous"):
        return existing["serial"]

    qc.run(["adb", "start-server"], timeout=3.0)
    mdns = qc.run(["adb", "mdns", "services"], timeout=2.0)
    candidates: list[str] = []
    if mdns and mdns.returncode == 0 and phone_ip:
        ip_tls, ip_tcp = [], []
        for line in mdns.stdout.splitlines():
            m = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
            if not m:
                continue
            addr = m.group(1)
            if not addr.startswith(phone_ip + ":"):
                continue
            if "_adb-tls-connect._tcp" in line:
                ip_tls.append(addr)
            else:
                ip_tcp.append(addr)
        candidates.extend(ip_tls + ip_tcp)

    if phone_ip:
        saved = qc.read_json(_adb_ports_path(), {})
        if isinstance(saved, dict) and saved.get(phone_ip):
            candidates.append(f"{phone_ip}:{saved[phone_ip]}")
        candidates.append(f"{phone_ip}:5555")

    seen: set[str] = set()
    for addr in candidates:
        if addr in seen:
            continue
        seen.add(addr)
        qc.run(["adb", "connect", addr], timeout=2.5)
        adb = _adb_device(include_battery=False)
        if adb.get("serial") and not adb.get("ambiguous"):
            return adb["serial"]
    return existing.get("serial", "")


def maybe_autoconnect_adb(phone_ip: str = "", *, trusted: bool = False) -> None:
    """Connects to wireless debugging if the phone has it on.

    Most of the time it is off. Then every try is for nothing, and the later ones come less often until
    the phone gets another address or was away for a while.
    """
    if not trusted or not shutil.which("adb"):
        return
    now = time.monotonic()
    with _ADB_CONNECT_LOCK:
        returned = phone_ip != _ADB_TRIES["ip"] or now - _ADB_TRIES["asked"] > 120.0
        _ADB_TRIES.update(ip=phone_ip, asked=now)
        if returned:
            _ADB_TRIES["pause"] = _ADB_PAUSE_MIN
        elif now < _ADB_TRIES["next"]:
            return
        _ADB_TRIES["next"] = now + _ADB_TRIES["pause"]

    def _work() -> None:
        serial = ""
        try:
            serial = _connect_wireless_adb_sync(phone_ip)
        except Exception as exc:
            logger.debug("Wireless ADB autoconnect failed: %s", exc)
        with _ADB_CONNECT_LOCK:
            _ADB_TRIES["pause"] = 60.0 if serial else min(_ADB_TRIES["pause"] * 2, _ADB_PAUSE_MAX)

    threading.Thread(target=_work, daemon=True).start()


_PAIR_NOTIF_LOCK = threading.Lock()
_PAIR_TOASTS: dict[str, session_bus.Toast] = {}


def dismiss_pair_notification(request_id: str = "") -> None:
    """Closes an active pairing toast once the request was handled elsewhere."""
    with _PAIR_NOTIF_LOCK:
        targets = [_PAIR_TOASTS.pop(request_id, None)] if request_id else list(_PAIR_TOASTS.values())
        if not request_id:
            _PAIR_TOASTS.clear()
    for toast in targets:
        if toast is not None:
            toast.cancel(close=True)


def announce_pair_request(name: str, code: str, request_id: str = "", *, renews: bool = False) -> None:
    """Shows an interactive pairing notification (works standalone) and opens custom pair UI if configured."""
    safe_name = "".join(ch for ch in str(name or "Smartphone") if ch >= " " and ch != "\x7f").strip()[:60] or "Smartphone"
    safe_code = "".join(ch for ch in str(code or "") if ch.isdigit() or ch == " ").strip()[:16]
    title = tr_pc("{name} wants to unlock with a new key", name=safe_name) if renews else tr_pc("{name} wants to pair", name=safe_name)

    def work() -> None:
        ui_cmd = config.pair_ui_cmd()
        if ui_cmd:
            qc.run(ui_cmd, timeout=5)
        if request_id:
            toast = session_bus.Toast(
                title,
                tr_pc("Code {code}. Only allow this if your phone shows the same code.", code=safe_code),
                icon="phone", urgency="critical",
                actions=[("approve", tr_pc("Allow")), ("deny", tr_pc("Deny"))],
            )
            with _PAIR_NOTIF_LOCK:
                _PAIR_TOASTS[request_id] = toast
            try:
                chosen = toast.wait(180) if toast.show() else ""
            finally:
                with _PAIR_NOTIF_LOCK:
                    if _PAIR_TOASTS.get(request_id) is toast:
                        _PAIR_TOASTS.pop(request_id, None)
            if chosen == "approve":
                res = sec.decide_pair_request(request_id, approve=True)
                if res.get("ok"):
                    sec.audit("desktop-notif", "PAIR_APPROVED", request_id)
                    if renews:
                        qc.notify(tr_pc("New key allowed"), tr_pc("{name} can unlock the Vault again", name=safe_name))
                    else:
                        qc.notify(tr_pc("Phone paired"), tr_pc("{name} can now use this PC", name=safe_name))
            elif chosen == "deny":
                res = sec.decide_pair_request(request_id, approve=False)
                if res.get("ok"):
                    sec.audit("desktop-notif", "PAIR_DENIED", request_id)
        else:
            session_bus.Toast(
                title,
                tr_pc("Code {code}. Allow it with: hyprlink pair approve", code=safe_code),
                icon="phone", urgency="critical",
            ).show()

    threading.Thread(target=work, daemon=True).start()


def adb_pairing_services() -> list[dict]:
    """Discovers Android Wireless Debugging pairing endpoints via `adb mdns services`."""
    if not shutil.which("adb"):
        return []
    qc.run(["adb", "start-server"], timeout=3.0)
    mdns = qc.run(["adb", "mdns", "services"], timeout=2.5)
    if not mdns or mdns.returncode != 0:
        return []
    found: list[dict] = []
    seen: set[str] = set()
    for line in mdns.stdout.splitlines():
        if "_adb-tls-pairing._tcp" not in line:
            continue
        m = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
        if not m:
            continue
        addr = m.group(1)
        if addr in seen:
            continue
        seen.add(addr)
        name = line.split()[0] if line.split() else "Android"
        found.append({"address": addr, "name": name})
    return found


def pair_wireless_adb(host_port: str, code: str) -> dict:
    """Pairs an Android phone over Wireless ADB (`adb pair <ip:port> <code>`) and connects immediately."""
    if not shutil.which("adb"):
        return {"ok": False, "error": tr("Install android-tools to connect the phone screen"), "action_message": tr("Install android-tools to connect the phone screen")}
    addr = (host_port or "").strip()
    pin = re.sub(r"\s+", "", str(code or ""))
    if not re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", addr):
        return {"ok": False, "error": tr("Enter the address shown on your phone, for example 192.168.1.42:37123"), "action_message": tr("Enter the address shown on your phone, for example 192.168.1.42:37123")}
    if not re.match(r"^\d{6}$", pin):
        return {"ok": False, "error": tr("Enter the 6-digit code shown on your phone"), "action_message": tr("Enter the 6-digit code shown on your phone")}
    qc.run(["adb", "start-server"], timeout=3.0)
    res = qc.run(["adb", "pair", addr], input=pin + "\n", timeout=12.0)  # not as an argument, which every user can read
    out = ((res.stdout or "") + " " + (res.stderr or "")).replace("Enter pairing code:", "").strip() if res else ""
    if not res or res.returncode != 0 or "successfully paired" not in out.lower():
        msg = out[:160] or tr("Pairing failed. Check the address and the code.")
        return {"ok": False, "error": msg, "action_message": msg}
    ip_only = addr.split(":", 1)[0]
    serial = _connect_wireless_adb_sync(ip_only)
    if serial:
        return {**phone_status(tr("Phone screen is ready")), "ok": True, "adb_paired": True}
    return {**phone_status(tr("Paired. Keep Wireless debugging turned on.")), "ok": True, "adb_paired": True}


def clear_phone_state() -> None:
    """Clears cached phone telemetry when no paired devices remain."""
    with _PHONE_LOCK:
        _phone_path().unlink(missing_ok=True)
    _adb_cache_path().unlink(missing_ok=True)


def phone_status(message: str = "") -> dict:
    has_paired = bool(sec.list_devices())
    st = _phone_state() if has_paired else {}
    app_recent = has_paired and (time.time() - st.get("last_seen", 0) < _RECENT_S)
    has_app_bat = app_recent and st.get("battery") is not None and int(st.get("battery", -1)) >= 0
    adb = _adb_device(include_battery=not has_app_bat)
    modes = [m for m, on in (("HyprLink", app_recent), ("ADB", bool(adb))) if on]
    battery = st.get("battery", -1) if has_app_bat else (adb.get("battery") if adb.get("battery") is not None else (-1 if not has_paired else st.get("battery", -1)))
    charging = bool(st.get("charging", False) if has_app_bat else adb.get("charging", st.get("charging", False) if has_paired else False))
    if has_paired and not has_app_bat and adb.get("battery") is not None:
        with _PHONE_LOCK:
            cur = _phone_state()
            if cur.get("battery") != adb["battery"] or bool(cur.get("charging", False)) != charging:
                cur["battery"] = adb["battery"]
                cur["charging"] = charging
                qc.write_json(_phone_path(), cur)
    return {
        "ok": True,
        "paired": has_paired,
        "connected": bool(modes),
        "name": (st.get("name") or adb.get("name") or "") if (has_paired or adb) else "",
        "ip": (st.get("ip") or adb.get("ip", "")) if (has_paired or adb) else "",
        "battery": battery if (battery is not None and (has_paired or adb)) else -1,
        "charging": charging if (has_paired or adb) else False,
        "connection_type": " · ".join(modes) or ("Not paired" if not has_paired else "Disconnected"),
        "last_seen": st.get("last_seen", 0) if has_paired else 0,
        "action_message": message,
        "ai_available": config.ai_available(),
        "ai_enabled": config.ai_enabled(),
        "adb_installed": bool(shutil.which("adb")),
        "scrcpy_installed": bool(shutil.which("scrcpy")),
        "adb_connected": bool(adb),
        "adb_serial": adb.get("serial", ""),
        "uinput_ready": uinput_status()["ready"],
        "uinput_command": UINPUT_SETUP_CMD,
    }


def _on_its_way(device_id: str, message: str) -> dict:
    """The answer after something was queued for the phone. `message` would be wrong if it is away."""
    if not device_id:
        return {**phone_status(tr("This PC is not paired with a phone")), "ok": False}
    if time.time() - _phone_state().get("last_seen", 0) >= _RECENT_S:
        message = tr("Your phone is not connected right now. It gets this as soon as it is back.")
    return phone_status(message)


def phone_send_clipboard() -> dict:
    clip_text = clip.read_clipboard()
    if not clip_text.strip():
        return phone_status(tr("The clipboard is empty"))
    device_id = _target_device()
    if device_id:
        _queue_push(f"pending_clipboard@{device_id}", clip_text)
    return _on_its_way(device_id, tr("Clipboard sent"))


_OLD_APP_FILE_LIMIT = 64 * 1024 * 1024  # apps up to 3.3 keep a file in memory and drop bigger ones silently


def _pick_files() -> list[str]:
    for picker in (
        ["zenity", "--file-selection", "--multiple", "--separator=\n", "--title=" + tr_pc("Send file to phone")],
        ["kdialog", "--getopenfilename", str(qc.HOME), "--multiple", "--separate-output"],
    ):
        if shutil.which(picker[0]):
            res = qc.run(picker, timeout=300)
            return res.stdout.splitlines() if res and res.returncode == 0 else []
    return []


def phone_share_file(path: str = "") -> dict:
    sources = []
    for chosen in [path.strip()] if path.strip() else _pick_files():
        with contextlib.suppress(OSError, RuntimeError):
            src = Path(chosen).expanduser().resolve()
            if chosen and src.is_file():
                sources.append((src, src.stat().st_size))
    if not sources:
        return phone_status(tr("No file selected"))
    device_id = _target_device()
    with _PHONE_LOCK:
        st = _phone_state()
        app = (st.get("app_versions") or {}).get(device_id)
        if app and not app.get("file_stream") and any(size > _OLD_APP_FILE_LIMIT for _src, size in sources):
            too_big = True
        else:
            too_big = False
            now = time.time()
            shares = {k: v for k, v in st.get("shared_files", {}).items() if v.get("expires", 0) > now}
            waiting = _waiting(st, f"pending_file@{device_id}")
            for src, size in sources:
                file_id = secrets.token_urlsafe(12)
                shares[file_id] = {"path": str(src), "expires": now + _FILE_TTL}
                waiting = [*waiting, {"id": file_id, "name": src.name, "size": size}]
            st["shared_files"] = shares
            if device_id:
                st[f"pending_file@{device_id}"] = waiting[-_PUSH_LIMIT:]
            qc.write_json(_phone_path(), st)
    if too_big:
        return {**phone_status(tr("The app on your phone is too old for files over 64 MB. Update HyprLink on the phone.")), "ok": False}
    if len(sources) > 1:
        return _on_its_way(device_id, tr("Sending {count} files…", count=len(sources)))
    return _on_its_way(device_id, tr("Sending {name}…", name=sources[0][0].name))


def phone_ping() -> dict:
    device_id = _target_device()
    if device_id:
        _queue_push(f"pending_ping@{device_id}", int(time.time()))
    adb = _adb_device()
    if adb.get("serial") and not adb.get("ambiguous"):
        qc.run(["adb", "-s", adb["serial"], "shell", "input", "keyevent", "KEYCODE_WAKEUP"])
        # One argument: the shell on the phone would take the text apart otherwise.
        qc.run(["adb", "-s", adb["serial"], "shell", shlex.join([
            "cmd", "notification", "post", "-S", "bigtext", "-t", "HyprLink", "hyprlink_ping", tr_pc("Your PC is looking for this phone"),
        ])])
        return phone_status(tr("Ringing your phone…"))
    return _on_its_way(device_id, tr("Ringing your phone…"))


def _ensure_adb_serial() -> str:
    st = _phone_state()
    return _connect_wireless_adb_sync(str(st.get("ip") or ""))


# While the mirror is open the phone must not fall asleep: on battery `--stay-awake` does nothing,
# so after the normal timeout (often 30 s) the phone locked itself and the scrcpy window froze.
# `--screen-off-timeout` only raises the timeout while scrcpy runs; the scrcpy server on the phone
# restores the old value when it exits, even if the client is killed. It stays bounded on purpose:
# scrcpy input counts as user activity, so the phone stays awake while it is used from the PC and
# still locks itself once nobody has touched it for this long.
SCRCPY_SCREEN_OFF_TIMEOUT = 600

# The mirror keeps the phone unlocked, so it must never outlive the desktop session's lock:
# the watcher ends scrcpy as soon as the desktop locks, and `--power-off-on-close` then turns the
# phone screen off, which locks it again. Arguments: serial, window title, package, mode, timeout.
_SCRCPY_SCRIPT = r"""
serial=$1 title=$2 pkg=$3 mode=$4 timeout=$5
desktop_locked() {
    pidof hyprlock >/dev/null 2>&1 && return 0
    [ "$(loginctl show-session auto -p LockedHint --value 2>/dev/null)" = yes ]
}
mirror() {
    scrcpy -s "$serial" --window-title="$title" --stay-awake --power-off-on-close \
        --screen-off-timeout="$timeout" "$@" &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        if desktop_locked; then
            kill "$pid" 2>/dev/null
            wait "$pid"
            exit 0
        fi
        sleep 2
    done
    wait "$pid"
}
case "$mode" in
    app)
        adb -s "$serial" shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
        mirror --start-app="$pkg" && exit 0
        adb -s "$serial" shell monkey -p "$pkg" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
        mirror
        ;;
    wake)
        adb -s "$serial" shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
        mirror
        ;;
    *)
        mirror
        ;;
esac
"""


def _desktop_locked() -> bool:
    res = qc.run(["pidof", "hyprlock"])
    if res and res.returncode == 0:
        return True
    res = qc.run(["loginctl", "show-session", "auto", "-p", "LockedHint", "--value"])
    return bool(res and res.returncode == 0 and res.stdout.strip() == "yes")


def launch_scrcpy(package: str = "", app_name: str = "", *, open_via_phone: bool = False) -> dict:
    pkg = (package or "").strip()
    if pkg and not _ANDROID_PKG_RE.fullmatch(pkg):
        return {"ok": False, "error": "Invalid Android package name"}
    if not shutil.which("scrcpy"):
        qc.notify(tr_pc("scrcpy is not installed"), tr_pc("Install scrcpy to see your phone screen on this PC."))
        return {"ok": False, "error": tr("scrcpy is not installed")}

    if _desktop_locked():
        return {"ok": False, "error": tr("Unlock the PC first"), "action_message": tr("Unlock the PC first")}

    serial = _ensure_adb_serial()
    if not serial:
        qc.notify(tr_pc("Phone screen is not set up"), tr_pc("Open HyprLink and select Set up next to Phone screen."))
        return {
            "ok": False,
            "adb_missing": True,
            "error": tr("Phone screen is not set up. Open HyprLink on the PC and select Set up next to Phone screen."),
            "action_message": tr("Set up the phone screen in HyprLink first"),
        }

    label = (app_name or pkg or tr_pc("Phone")).strip()
    title = f"HyprLink · {label}"
    # Modes: "app" = scrcpy starts the app itself; "wake" = the phone already opened it; "" = plain mirror.
    mode = "app" if pkg and not open_via_phone else ("wake" if open_via_phone else "")
    subprocess.Popen(
        ["sh", "-c", _SCRCPY_SCRIPT, "_", serial, title, pkg if mode == "app" else "", mode, str(SCRCPY_SCREEN_OFF_TIMEOUT)],
        env=qc.wayland_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    return phone_status(tr("Opening {name}…", name=label))
