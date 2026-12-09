"""Desktop control routes: theme, media, input, macros, actions, windows, system, screen & audio streaming."""

from __future__ import annotations

import os
import signal
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import common as qc
from .. import config
from .. import desktop as desk
from .. import security as sec
from . import MEDIA_ACTION_ALIASES, Request, chat_busy, route


@route("GET", "/api/v1/theme")
def theme(r: Request):
    return {"ok": True, "theme": desk.theme_palette()}


@route("GET", "/api/v1/media", module="media")
def media(r: Request):
    return desk.media_state()


@route("GET", "/api/v1/media/wait")
def media_wait(r: Request):
    battery, charging = r.q("battery"), r.q("charging").lower()
    if battery.isdigit() or charging in ("1", "true", "0", "false") or r.q("model"):
        desk.update_phone(
            ip=r.ip,
            name=r.q("model"),
            battery=int(battery) if battery.isdigit() else None,
            charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
        )
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    try:
        timeout = float(r.q("timeout", "25"))
    except ValueError:
        timeout = 25.0
    try:
        clip_seq = int(r.q("clip_seq", "-1"))
    except ValueError:
        clip_seq = -1
    allow_clip = config.module_enabled("clipboard") and (r.h.vault_open({}) or not config.strict_vault_enabled())
    return desk.wait_for_media_change(
        r.q("since")[:32],
        timeout,
        clip_seq,
        include_media=config.module_enabled("media"),
        include_clipboard=allow_clip,
    )


@route("GET", "/api/v1/media/art", module="media")
def media_art(r: Request):
    art = desk.media_art()
    if not art:
        return 404, {"ok": False, "error": "No cover art"}
    r.h.send_bytes(200, art[0], art[1])


@route("POST", "/api/v1/media", module="media")
def media_control(r: Request):
    volume, position = r.b("volume", None), r.b("position", None)
    return desk.media_control(
        str(r.b("action") or ""),
        int(round(float(volume))) if volume is not None else None,
        float(position) if position is not None else None,
    )


@route("GET", "/api/v1/display", module="media")
def display(r: Request):
    return {"ok": True, "brightness": desk.brightness()}


@route("POST", "/api/v1/display", module="media")
def display_set(r: Request):
    return {"ok": True, "brightness": desk.brightness(int(r.b("brightness", 50)))}


@route("POST", "/api/v1/input/mouse", strict_vault=True)
def input_mouse(r: Request):
    is_screen_click = r.b("norm_x", None) is not None and r.b("norm_y", None) is not None
    if is_screen_click:
        if not (config.module_enabled("screen") or config.module_enabled("trackpad")):
            return 403, {"ok": False, "feature_disabled": True, "module": "screen", "error": "Live screen input is disabled on desktop."}
    elif not config.module_enabled("trackpad"):
        return 403, {"ok": False, "feature_disabled": True, "module": "trackpad", "error": "Trackpad is disabled on desktop."}
    ok, coords = True, None
    if is_screen_click:
        coords = desk.move_cursor_normalized(float(r.b("norm_x")), float(r.b("norm_y")), str(r.b("output") or "")[:32] or None)
        ok = coords is not None
        time.sleep(0.02)
    dx, dy = float(r.b("dx") or 0), float(r.b("dy") or 0)
    sy, sx = float(r.b("scroll_y") or 0), float(r.b("scroll_x") or 0)
    if dx or dy:
        ok = desk.UINPUT.move(dx, dy) and ok
    if sy or sx:
        ok = desk.UINPUT.scroll(sy, sx) and ok
    if r.b("button"):
        ok = desk.UINPUT.click(str(r.b("button")), str(r.b("action") or "click")) and ok
    return {"ok": ok, "coords": coords}


@route("POST", "/api/v1/input/keyboard", module="keyboard", strict_vault=True)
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


@route("GET", "/api/v1/macros", module="macropad", strict_vault=True)
def get_macros(r: Request):
    return {"ok": True, "macros": desk.list_macros()}


@route("POST", "/api/v1/macros", module="macropad", strict_vault=True)
def post_macros(r: Request):
    act = str(r.b("action") or "save").strip().lower()
    if act == "delete":
        return {"ok": True, "macros": desk.delete_macro(str(r.b("id") or ""))}
    return {"ok": True, "macros": desk.save_macro(r.body)}


@route("POST", "/api/v1/desktop/action")
def desktop_action(r: Request):
    action = str(r.b("action") or "").strip()
    if action in MEDIA_ACTION_ALIASES:
        if not (config.module_enabled("media") or config.module_enabled("quick_actions")):
            return 403, {"ok": False, "feature_disabled": True, "module": "media", "error": "Media controls are disabled on desktop."}
        desk.media_control(MEDIA_ACTION_ALIASES[action])
        return {"ok": True, "action": action}
    if config.strict_vault_enabled() and not r.h.vault_open(r.body):
        return 403, {"ok": False, "requires_2fa": True, "shell_locked": True, "error": "Vault is locked (Strict Vault)."}
    if action.startswith("workspace_") and action[10:].isdigit():
        if not config.module_enabled("workspaces"):
            return 403, {"ok": False, "feature_disabled": True, "module": "workspaces", "error": "Workspaces are disabled on desktop."}
        ws = int(action[10:])
        if 1 <= ws <= 10:
            return {"ok": qc.hypr_action("workspace", workspace=ws), "action": action}
    if not config.module_enabled("quick_actions"):
        return 403, {"ok": False, "feature_disabled": True, "module": "quick_actions", "error": "Quick actions are disabled on desktop."}
    if action in ("monitors_on", "fullscreen", "close_window"):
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


@route("GET", "/api/v1/windows", module="windows", strict_vault=True)
def windows(r: Request):
    return {"ok": True, "windows": desk.hypr_windows(), "processes": desk.top_processes()}


@route("POST", "/api/v1/windows/action", module="windows", strict_vault=True)
def window_action(r: Request):
    action = str(r.b("action") or "")
    if action == "kill_process":
        if not r.h.vault_open(r.body):
            return 403, {"ok": False, "requires_2fa": True, "error": "Vault is locked."}
        pid = int(r.b("pid") or 0)
        proc = Path(f"/proc/{pid}")
        if pid <= 1 or not proc.exists() or proc.stat().st_uid != os.getuid():
            return 400, {"ok": False, "error": "Invalid PID"}
        os.kill(pid, signal.SIGKILL if r.b("force") else signal.SIGTERM)
        sec.audit(r.ip, "KILL_PROCESS", str(pid))
        time.sleep(0.15)
    elif not desk.window_action(action, str(r.b("address") or ""), int(r.b("workspace") or 1)):
        return 400, {"ok": False, "error": f"Window action failed: {action}"}
    time.sleep(0.1)
    return {"ok": True, "action": action, "windows": desk.hypr_windows(), "processes": desk.top_processes()}


@route("GET", "/api/v1/system", module="windows", strict_vault=True)
def system(r: Request):
    return {"ok": True, "busy": chat_busy(), **desk.system_info()}


@route("GET", "/api/v1/screenshot.jpg", vault=True, module="screen")
def screenshot(r: Request):
    try:
        scale, quality = float(r.q("scale", "1")), int(r.q("q", "75"))
    except ValueError:
        scale, quality = 1.0, 75
    data = desk.screenshot_jpeg(scale, quality, r.q("output")[:32] or None)
    if not data:
        return 500, {"ok": False, "error": "Screenshot failed"}
    r.h.send_bytes(200, data, "image/jpeg")


@route("GET", "/api/v1/screen/stream", vault=True, module="screen")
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
    last_vault_check = last_mon_check

    def capture(name: str | None, sc: float) -> bytes | None:
        return desk.screenshot_jpeg(sc, quality, None, env=env, resolved_output=name, snap_scale=False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(capture, out_name, eff_scale)
        try:
            while True:
                t0 = time.monotonic()
                if t0 - last_vault_check >= 3.0:
                    last_vault_check = t0
                    if not h.vault_open({}):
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


@route("GET", "/api/v1/audio/stream", vault=True, module="screen")
def audio_stream(r: Request):
    try:
        rate = max(16000, min(48000, int(r.q("rate", "48000"))))
        channels = 1 if int(r.q("channels", "2")) == 1 else 2
    except ValueError:
        rate, channels = 48000, 2

    proc = desk.start_desktop_audio_stream(rate=rate, channels=channels)
    if not proc or not proc.stdout:
        return 503, {"ok": False, "error": "PipeWire audio capture unavailable"}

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
    last_vault_check = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            if now - last_vault_check >= 4.0:
                last_vault_check = now
                if not h.vault_open({}):
                    break
            data = proc.stdout.read(chunk_size)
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
