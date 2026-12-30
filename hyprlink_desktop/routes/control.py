"""Desktop control routes: theme, media, input, macros, actions, windows, system, screen & audio streaming."""

from __future__ import annotations

import os
import select
import signal
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import common as qc
from .. import config
from .. import desktop as desk
from .. import policy as pol
from .. import security as sec
from . import MEDIA_ACTION_ALIASES, Request, chat_busy, route
from ..i18n import tr


@route("GET", "/api/v1/theme", access="device", capability="theme.read")
def theme(r: Request):
    return {"ok": True, "theme": desk.theme_palette()}


@route("GET", "/api/v1/media", access="module", module="media", capability="media.read")
def media(r: Request):
    return desk.media_state()


@route("GET", "/api/v1/media/wait", access="device", capability="media.wait")
def media_wait(r: Request):
    # With `push` the app also wants to hear about pushes: what it was told last, "-" for nothing yet.
    push = r.q("push")[:32]
    battery, charging = r.q("battery"), r.q("charging").lower()
    if battery.isdigit() or charging in ("1", "true", "0", "false") or r.q("model") or r.q("app_version"):
        desk.update_phone(
            ip=r.ip,
            name=r.q("model"),
            battery=int(battery) if battery.isdigit() else None,
            charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
            device_id=r.auth.device_id,
            app_version=r.q("app_version")[:16],
        )
    if sec.list_devices() and pol.feature_allowed(r.auth, "scrcpy"):
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    try:
        timeout = float(r.q("timeout", "25"))
    except ValueError:
        timeout = 25.0
    try:
        clip_seq = int(r.q("clip_seq", "-1"))
    except ValueError:
        clip_seq = -1
    allow_media = pol.feature_allowed(r.auth, "media")
    allow_clip = pol.feature_allowed(r.auth, "clipboard")
    seen_at = time.monotonic()

    def still_here() -> bool:
        nonlocal seen_at
        if time.monotonic() - seen_at > 20.0:
            seen_at = time.monotonic()
            desk.update_phone(device_id=r.auth.device_id)
        return pol.is_stream_authorized(r.auth, r.policy)

    device_id = "" if r.auth.is_local else r.auth.device_id

    def waiting() -> str:
        return desk.pushes_waiting(pol.allowed_pushes(r.auth), device_id=device_id)

    res = desk.wait_for_media_change(
        r.q("since")[:32],
        timeout,
        clip_seq,
        include_media=allow_media,
        include_clipboard=allow_clip,
        is_authorized=still_here,
        pushes=waiting if push else None,
        push_seen=push,
    )
    if res.get("revoked"):
        return 401, {"ok": False, "error": tr("This phone is no longer signed in")}
    if push and desk.take_pending_pushes({"pending_ping"}, device_id=device_id):
        # The background service rings by itself, also when the app is closed.
        res["ring"] = True
        res["push"] = waiting()
    return res


@route("GET", "/api/v1/media/art", access="module", module="media", capability="media.art")
def media_art(r: Request):
    art = desk.media_art()
    if not art:
        return 404, {"ok": False, "error": "No cover art"}
    r.h.send_bytes(200, art[0], art[1])


@route("POST", "/api/v1/media", access="module", module="media", capability="media.control")
def media_control(r: Request):
    volume, position = r.b("volume", None), r.b("position", None)
    try:
        vol_i = int(round(float(volume))) if volume is not None else None
        pos_f = float(position) if position is not None else None
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "Invalid media parameters"}
    return desk.media_control(str(r.b("action") or ""), vol_i, pos_f)


@route("GET", "/api/v1/display", access="module", module="media", capability="display.read")
def display(r: Request):
    return {"ok": True, "brightness": desk.brightness()}


@route("POST", "/api/v1/display", access="module", module="media", capability="display.write")
def display_set(r: Request):
    try:
        pct = int(r.b("brightness", 50))
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "Invalid brightness value"}
    return {"ok": True, "brightness": desk.brightness(pct)}


@route("POST", "/api/v1/input/mouse", access="device", capability="input.mouse")
def input_mouse(r: Request):
    is_screen_click = r.b("norm_x", None) is not None and r.b("norm_y", None) is not None
    # Strictly authorize normalized screen clicks against "screen" (never fall back to "trackpad")
    target_mod = "screen" if is_screen_click else "trackpad"
    deny = pol.check_module_and_vault(r.auth, r.policy, r.h.headers, r.body, dynamic_module=target_mod)
    if deny is not None:
        return deny
    try:
        nx = float(r.b("norm_x")) if is_screen_click else 0.0
        ny = float(r.b("norm_y")) if is_screen_click else 0.0
        dx, dy = float(r.b("dx") or 0), float(r.b("dy") or 0)
        sy, sx = float(r.b("scroll_y") or 0), float(r.b("scroll_x") or 0)
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "Invalid mouse coordinates"}
    ok, coords = True, None
    if is_screen_click:
        coords = desk.move_cursor_normalized(nx, ny, str(r.b("output") or "")[:32] or None)
        ok = coords is not None
        time.sleep(0.02)
    if dx or dy:
        ok = desk.UINPUT.move(dx, dy) and ok
    if sy or sx:
        ok = desk.UINPUT.scroll(sy, sx) and ok
    if r.b("button"):
        ok = desk.UINPUT.click(str(r.b("button")), str(r.b("action") or "click")) and ok
    return {"ok": ok, "coords": coords}


@route("POST", "/api/v1/input/keyboard", access="module", module="keyboard", capability="input.keyboard")
def input_keyboard(r: Request):
    mods = r.b("modifiers", None) or r.b("mods", None) or []
    ok = True
    if r.b("text"):
        ok = desk.UINPUT.type_text(str(r.b("text")))
    elif r.b("key"):
        ok = desk.UINPUT.key(str(r.b("key")), [str(m) for m in mods] if isinstance(mods, list) else [])
    if r.b("enter", False) and (r.b("text") or not r.b("key")):
        ok = desk.UINPUT.key("enter") and ok
    return {"ok": ok}


@route("GET", "/api/v1/macros", access="module", module="macropad", capability="macros.read")
def get_macros(r: Request):
    return {"ok": True, "macros": desk.list_macros()}


@route("POST", "/api/v1/macros", access="module", module="macropad", capability="macros.write")
def post_macros(r: Request):
    act = str(r.b("action") or "save").strip().lower()
    if act == "delete":
        return {"ok": True, "macros": desk.delete_macro(str(r.b("id") or ""))}
    return {"ok": True, "macros": desk.save_macro(r.body)}


@route("POST", "/api/v1/desktop/action", access="device", capability="desktop.action")
def desktop_action(r: Request):
    """Enforces centralized module & Vault authorization STRICTLY BEFORE executing any desktop action."""
    action = str(r.b("action") or "").strip()
    # Strictly authorize every action against its actual target module (no disabled-module fallback)
    if action in MEDIA_ACTION_ALIASES:
        target_mod = "media"
    elif action.startswith("workspace_") and action[10:].isdigit():
        target_mod = "workspaces"
    else:
        target_mod = "quick_actions"

    deny = pol.check_module_and_vault(r.auth, r.policy, r.h.headers, r.body, dynamic_module=target_mod)
    if deny is not None:
        return deny

    if action in MEDIA_ACTION_ALIASES:
        desk.media_control(MEDIA_ACTION_ALIASES[action])
        return {"ok": True, "action": action}
    if action.startswith("workspace_") and action[10:].isdigit():
        ws = int(action[10:])
        if 1 <= ws <= 10:
            return {"ok": qc.hypr_action("workspace", workspace=ws), "action": action}
        return 400, {"ok": False, "error": "Workspace out of range"}
    if action in ("monitors_on", "monitors_off", "fullscreen", "toggle_floating", "close_window"):
        return {"ok": qc.hypr_action(action), "action": action}
    actions_map = config.desktop_actions_map()
    if action not in actions_map:
        return 400, {"ok": False, "error": f"Unknown desktop action: {action}"}
    res = qc.run(actions_map[action], timeout=8)
    return {
        "ok": bool(res and res.returncode == 0),
        "action": action,
        "theme": desk.theme_palette() if action == "toggle_theme" else None,
    }


@route("GET", "/api/v1/windows", access="module", module="windows", capability="windows.read")
def windows(r: Request):
    return {"ok": True, "windows": desk.hypr_windows(), "processes": desk.top_processes(include_args=r.auth.vault_unlocked)}


# Killing these from the phone would take down the bridge itself, unlock the screen
# (hyprlock), end the whole session (compositor) or the user's service manager.
PROTECTED_PROCESS_NAMES = frozenset({"hyprlock", "Hyprland", "systemd"})


def is_protected_process(pid: int) -> bool:
    if pid in (os.getpid(), os.getppid()):
        return True
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return True  # cannot identify it: refuse rather than guess
    return comm in PROTECTED_PROCESS_NAMES


@route("POST", "/api/v1/windows/action", access="module", module="windows", capability="windows.action")
def window_action(r: Request):
    action = str(r.b("action") or "")
    if action == "kill_process":
        if not r.auth.vault_unlocked:
            return 403, {"ok": False, "requires_2fa": True, "requires_vault": True, "error": tr("Locked. Unlock with your fingerprint first.")}
        try:
            pid = int(r.b("pid") or 0)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "Invalid PID"}
        proc = Path(f"/proc/{pid}")
        try:
            # pidfd pins the exact process, so a recycled PID cannot be hit after the checks below.
            pidfd = os.pidfd_open(pid) if pid > 1 and hasattr(os, "pidfd_open") else -1
        except OSError:
            return 400, {"ok": False, "error": "Invalid PID"}
        try:
            if pid <= 1 or not proc.exists() or proc.stat().st_uid != os.getuid():
                return 400, {"ok": False, "error": "Invalid PID"}
            if is_protected_process(pid):
                sec.audit(r.ip, "KILL_PROCESS_BLOCKED", str(pid))
                return 403, {"ok": False, "error": tr("This program can't be quit from the phone")}
            sig = signal.SIGKILL if r.b("force") else signal.SIGTERM
            if pidfd >= 0:
                signal.pidfd_send_signal(pidfd, sig)
            else:
                os.kill(pid, sig)
        except ProcessLookupError:
            return 400, {"ok": False, "error": "Invalid PID"}
        finally:
            if pidfd >= 0:
                os.close(pidfd)
        sec.audit(r.ip, "KILL_PROCESS", str(pid))
        time.sleep(0.15)
    else:
        try:
            ws = int(r.b("workspace") or 1)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "Invalid workspace"}
        if not desk.window_action(action, str(r.b("address") or ""), ws):
            return 400, {"ok": False, "error": tr("Couldn't change the window")}
    time.sleep(0.1)
    return {"ok": True, "action": action, "windows": desk.hypr_windows(), "processes": desk.top_processes(include_args=r.auth.vault_unlocked)}


@route("GET", "/api/v1/system", access="module", module="windows", capability="system.info")
def system(r: Request):
    return {"ok": True, "busy": chat_busy(), **desk.system_info(include_args=r.auth.vault_unlocked)}


@route("GET", "/api/v1/screenshot.jpg", access="module", module="screen", capability="screen.screenshot")
def screenshot(r: Request):
    try:
        scale, quality = float(r.q("scale", "1")), int(r.q("q", "75"))
    except ValueError:
        scale, quality = 1.0, 75
    data = desk.screenshot_jpeg(scale, quality, r.q("output")[:32] or None)
    if not data:
        return 500, {"ok": False, "error": tr("Couldn't capture the screen")}
    r.h.send_bytes(200, data, "image/jpeg")


@route("GET", "/api/v1/screen/stream", access="module", module="screen", capability="screen.stream")
def screen_stream(r: Request):
    try:
        scale = float(r.q("scale", "0.75"))
        quality = int(r.q("q", "55"))
        max_fps = max(1, min(25, int(r.q("fps", "15"))))
    except ValueError:
        scale, quality, max_fps = 0.75, 55, 15
    output_req = r.q("output")[:32] or None
    min_interval = 1.0 / max_fps
    boundary = b"hyprframe"

    h = r.h
    h.close_connection = True
    try:
        h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    h.send_response(200)
    h.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={boundary.decode()}")
    h.send_header("Cache-Control", "no-store, no-cache")
    h.send_header("Connection", "close")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()

    env = qc.wayland_env()
    mon = desk.resolve_monitor(output_req)
    out_name = str(mon["name"]) if mon else None
    eff_scale = desk._fast_grim_scale(mon, scale)
    last_mon_check = time.monotonic()
    last_auth_check = last_mon_check

    def capture(name: str | None, sc: float) -> bytes | None:
        return desk.screenshot_jpeg(sc, quality, None, env=env, resolved_output=name, snap_scale=False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(capture, out_name, eff_scale)
        try:
            while True:
                t0 = time.monotonic()
                if t0 - last_auth_check >= 2.0:
                    last_auth_check = t0
                    if not pol.is_stream_authorized(r.auth, r.policy):
                        break
                if output_req == "focused" and t0 - last_mon_check >= 1.5:
                    last_mon_check = t0
                    mon = desk.resolve_monitor(output_req)
                    out_name = str(mon["name"]) if mon else None
                    eff_scale = desk._fast_grim_scale(mon, scale)

                frame = pending.result(timeout=5.0)
                pending = pool.submit(capture, out_name, eff_scale)
                if frame:
                    header = (
                        b"--" + boundary + b"\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n"
                    )
                    h.wfile.write(header)
                    h.wfile.write(frame)
                    h.wfile.write(b"\r\n")
                    h.wfile.flush()
                else:
                    time.sleep(0.25)

                elapsed = time.monotonic() - t0
                if elapsed < min_interval:
                    time.sleep(min_interval - elapsed)
        except (BrokenPipeError, ConnectionResetError, OSError, ssl.SSLError, TimeoutError):
            pass


@route("GET", "/api/v1/audio/stream", access="module", module="screen", capability="screen.audio")
def audio_stream(r: Request):
    try:
        rate = max(16000, min(48000, int(r.q("rate", "48000"))))
        channels = 1 if int(r.q("channels", "2")) == 1 else 2
    except ValueError:
        rate, channels = 48000, 2

    proc = desk.start_desktop_audio_stream(rate=rate, channels=channels)
    if not proc or not proc.stdout:
        return 503, {"ok": False, "error": tr("PC audio is not available")}

    h = r.h
    h.close_connection = True
    try:
        h.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    h.send_response(200)
    h.send_header("Content-Type", f"audio/L16; rate={rate}; channels={channels}")
    h.send_header("Cache-Control", "no-store, no-cache")
    h.send_header("Connection", "close")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()

    chunk_size = max(1024, (rate * channels * 2) // 50)
    last_auth_check = time.monotonic()
    stdout_fd = proc.stdout.fileno()
    try:
        while True:
            now = time.monotonic()
            if now - last_auth_check >= 2.0:
                last_auth_check = now
                if not pol.is_stream_authorized(r.auth, r.policy):
                    break
            ready, _, _ = select.select([stdout_fd], [], [], 2.0)
            if not ready:
                continue
            data = os.read(stdout_fd, chunk_size)
            if not data:
                break
            h.wfile.write(data)
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError, ssl.SSLError):
        pass
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
