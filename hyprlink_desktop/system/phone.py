"""Phone presence, Wireless ADB, scrcpy mirroring, file push, pairing notifications, and KDE Connect fallback."""

from __future__ import annotations

import logging
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from .. import clipboard as clip
from .. import common as qc
from .. import config
from .. import security as sec
from .. import session_bus
from ..i18n import tr, tr_pc
from .uinput import UINPUT_SETUP_CMD, uinput_status

logger = logging.getLogger(__name__)
_PHONE_LOCK = threading.Lock()
_ADB_CONNECT_LOCK = threading.Lock()
_ADB_CONNECT_LAST = 0.0
_ANDROID_PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def kde_devices() -> list[dict]:
    res = qc.run(["kdeconnect-cli", "-a"], timeout=1.5)
    devices = []
    for line in (res.stdout.splitlines() if res else []):
        m = re.match(r"^- (.+?): (\S+) \((.*)\)$", line.strip())
        if m:
            status = m.group(3).lower()
            devices.append({
                "id": m.group(2),
                "name": m.group(1),
                "paired": "paired" in status,
                "reachable": "reachable" in status,
                "status": m.group(3),
            })
    return devices


def kde_push(device_id: str = "", text: str = "", url: str = "", ping: str = "") -> dict:
    if not shutil.which("kdeconnect-cli"):
        return {"ok": False, "error": "kdeconnect-cli not installed"}
    known = kde_devices()
    if device_id:
        clean_dev = device_id.strip()
        if clean_dev.startswith("-") or not any(d["id"] == clean_dev for d in known):
            return {"ok": False, "error": "Unknown or invalid KDE Connect device ID"}
        dev = clean_dev
    else:
        reachable = [d["id"] for d in known if d["reachable"] and d["paired"]]
        if len(reachable) > 1:
            return {"ok": False, "error": "Several KDE Connect devices are reachable — choose one"}
        dev = reachable[0] if reachable else ""
    if not dev:
        return {"ok": False, "error": "No reachable KDE Connect device"}
    clean_url = (url or "").strip()
    if clean_url:
        parsed = urllib.parse.urlparse(clean_url)
        if clean_url.startswith("-") or parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"ok": False, "error": "Only http:// and https:// URLs may be pushed via KDE Connect"}
    # The same D-Bus calls kdeconnect-cli makes, without putting the text into its arguments.
    errors = []
    for plugin, method, signature, value in (
        ("share", "shareUrls", "(as)", [clean_url] if clean_url else None),
        ("share", "shareText", "(s)", text),
        ("ping", "sendPing", "(s)", ping),
    ):
        if value:
            error = session_bus.call(
                "org.kde.kdeconnect", f"/modules/kdeconnect/devices/{dev}/{plugin}",
                f"org.kde.kdeconnect.device.{plugin}", method, signature, (value,),
            )
            if error:
                errors.append(error)
    return {"ok": not errors, "device_id": dev, "errors": errors}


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
            versions[device_id] = {"version": app_version, "seen": int(time.time())}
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


def _queue_push(key: str, value) -> None:
    with _PHONE_LOCK:
        st = _phone_state()
        st[key] = value
        qc.write_json(_phone_path(), st)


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
        pushes = {k: st.pop(k) for k in keys if st.get(k)}
        if device_id:
            for k in keys:
                scoped = st.pop(f"{k}@{device_id}", None)
                if scoped:
                    pushes[k] = scoped
        if pushes:
            qc.write_json(_phone_path(), st)
        return pushes


def pushed_file(file_id: str) -> Path | None:
    shares = _phone_state().get("shared_files", {})
    entry = shares.get(file_id) if isinstance(shares, dict) else None
    if not entry or entry.get("expires", 0) < time.time():
        return None
    path = Path(entry["path"])
    return path if path.is_file() else None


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
    global _ADB_CONNECT_LAST
    if not trusted or not shutil.which("adb"):
        return
    now = time.monotonic()
    with _ADB_CONNECT_LOCK:
        if now - _ADB_CONNECT_LAST < 25.0:
            return
        _ADB_CONNECT_LAST = now

    def _work() -> None:
        try:
            _connect_wireless_adb_sync(phone_ip)
        except Exception as exc:
            logger.debug("Wireless ADB autoconnect failed: %s", exc)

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


def announce_pair_request(name: str, code: str, request_id: str = "") -> None:
    """Shows an interactive pairing notification (works standalone) and opens custom pair UI if configured."""
    safe_name = "".join(ch for ch in str(name or "Smartphone") if ch >= " " and ch != "\x7f").strip()[:60] or "Smartphone"
    safe_code = "".join(ch for ch in str(code or "") if ch.isdigit() or ch == " ").strip()[:16]

    def work() -> None:
        ui_cmd = config.pair_ui_cmd()
        if ui_cmd:
            qc.run(ui_cmd, timeout=5)
        if request_id:
            toast = session_bus.Toast(
                tr_pc("{name} wants to pair", name=safe_name),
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
                    qc.notify(tr_pc("Phone paired"), tr_pc("{name} can now use this PC", name=safe_name))
            elif chosen == "deny":
                res = sec.decide_pair_request(request_id, approve=False)
                if res.get("ok"):
                    sec.audit("desktop-notif", "PAIR_DENIED", request_id)
        else:
            session_bus.Toast(
                tr_pc("{name} wants to pair", name=safe_name),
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
    res = qc.run(["adb", "pair", addr, pin], timeout=12.0)
    out = ((res.stdout or "") + " " + (res.stderr or "")).strip() if res else ""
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
    app_recent = has_paired and (time.time() - st.get("last_seen", 0) < 45)
    has_app_bat = app_recent and st.get("battery") is not None and int(st.get("battery", -1)) >= 0
    adb = _adb_device(include_battery=not has_app_bat)
    kde = next((d for d in kde_devices() if d["reachable"]), None) if has_paired else None
    modes = [m for m, on in (("HyprLink", app_recent), ("ADB", bool(adb)), ("KDE Connect", bool(kde))) if on]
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
        "name": (st.get("name") or adb.get("name") or (kde["name"] if kde else "")) if (has_paired or adb) else "",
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


def phone_send_clipboard() -> dict:
    clip_text = clip.read_clipboard()
    if not clip_text.strip():
        return phone_status(tr("The clipboard is empty"))
    device_id = _target_device()
    if device_id:
        _queue_push(f"pending_clipboard@{device_id}", clip_text)
    kde_push(text=clip_text)
    return phone_status(tr("Clipboard sent"))


def phone_share_file(path: str = "") -> dict:
    chosen = path.strip()
    if not chosen:
        for picker in (["zenity", "--file-selection", "--title=" + tr_pc("Send file to phone")], ["kdialog", "--getopenfilename", str(qc.HOME)]):
            if shutil.which(picker[0]):
                res = qc.run(picker, timeout=300)
                chosen = res.stdout.strip() if res and res.returncode == 0 else ""
                break
    src = Path(chosen).expanduser().resolve() if chosen else None
    if not src or not src.is_file():
        return phone_status(tr("No file selected"))
    file_id = secrets.token_urlsafe(12)
    device_id = _target_device()
    with _PHONE_LOCK:
        st = _phone_state()
        shares = {k: v for k, v in st.get("shared_files", {}).items() if v.get("expires", 0) > time.time()}
        shares[file_id] = {"path": str(src), "expires": time.time() + 900}
        st["shared_files"] = shares
        if device_id:
            st[f"pending_file@{device_id}"] = {"id": file_id, "name": src.name, "size": src.stat().st_size}
        qc.write_json(_phone_path(), st)
    adb = _adb_device()
    if adb.get("serial") and not adb.get("ambiguous"):
        qc.run(["adb", "-s", adb["serial"], "push", str(src), f"/sdcard/Download/HyprLink/{src.name}"], timeout=60)
    return phone_status(tr("Sending {name}…", name=src.name))


def phone_ping() -> dict:
    device_id = _target_device()
    if device_id:
        _queue_push(f"pending_ping@{device_id}", int(time.time()))
    kde_push(ping=tr_pc("Your PC is looking for this phone"))
    adb = _adb_device()
    if adb.get("serial") and not adb.get("ambiguous"):
        qc.run(["adb", "-s", adb["serial"], "shell", "input", "keyevent", "KEYCODE_WAKEUP"])
        qc.run([
            "adb", "-s", adb["serial"], "shell", "cmd", "notification", "post",
            "-S", "bigtext", "-t", "HyprLink", "hyprlink_ping", tr_pc("Your PC is looking for this phone"),
        ])
    return phone_status(tr("Ringing your phone…"))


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
