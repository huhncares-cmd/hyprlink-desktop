"""Facade re-exporting HyprLink desktop subsystems (media, Hyprland, uinput, phone, notifications, files, clipboard)."""

from __future__ import annotations

from pathlib import Path

from . import clipboard as clip
from .system.files import (
    is_safe_open_target,
    json_dumps,
    list_directory,
    safe_user_path,
    save_incoming_file,
    theme_palette,
    write_clipboard_media,
    xdg_open,
)
from .system.uploads import NoSpace, finished_upload, receive_upload, upload_offset, valid_upload  # noqa: F401
from .system.hyprland import (
    _fast_grim_scale,  # noqa: F401
    active_window_brief,
    brightness,
    delete_macro,
    hypr_windows,
    list_macros,
    move_cursor_normalized,
    resolve_monitor,
    save_macro,
    screenshot_jpeg,
    system_info,
    top_processes,
    window_action,
)
from .system.media import (
    media_art,
    media_control,
    media_state,
    start_desktop_audio_stream,
    wait_for_media_change,
)
from .system.notifications import (
    clear_phone_notifications,
    forget_phone_notification,
    handle_phone_notification,
    phone_notifications,
    queue_phone_action,
    queue_phone_dismiss,
    queue_phone_open,
    queue_phone_reply,
    resolve_notification_target,
    split_notification_ref,
    wait_phone_commands,
)
from .system.phone import (
    _adb_device,  # noqa: F401
    _phone_state,  # noqa: F401
    adb_pairing_services,
    announce_pair_request,
    dismiss_pair_notification,
    launch_scrcpy,
    maybe_autoconnect_adb,
    pair_wireless_adb,
    phone_app_versions,
    phone_ping,
    phone_send_clipboard,
    phone_share_file,
    phone_status,
    pushed_file,
    pushed_file_transfer,
    pushes_waiting,
    take_pending_pushes,
    update_phone,
)
from .system.uinput import (
    UINPUT,
    UINPUT_SETUP_CMD,
    UINPUT_UDEV_RULE,
    UInput,
    setup_uinput_permission,
    uinput_status,
)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

read_clipboard_item = clip.read_clipboard_item
read_clipboard = clip.read_clipboard
write_clipboard = clip.write_clipboard
clipboard_history = clip.clipboard_history
clipboard_action = clip.clipboard_action
select_clipboard_entry = clip.select_clipboard_entry
clipboard_media_file = clip.clipboard_media_file
clipboard_media_meta = clip.clipboard_media_meta
safe_media_response_headers = clip.safe_media_response_headers
sanitize_mime = clip.sanitize_mime
clipboard_live_state = clip.clipboard_live_state

__all__ = [
    "ASSETS_DIR",
    "UINPUT",
    "UINPUT_SETUP_CMD",
    "UINPUT_UDEV_RULE",
    "UInput",
    "active_window_brief",
    "adb_pairing_services",
    "announce_pair_request",
    "brightness",
    "clear_phone_notifications",
    "clipboard_action",
    "clipboard_history",
    "clipboard_live_state",
    "clipboard_media_file",
    "delete_macro",
    "dismiss_pair_notification",
    "forget_phone_notification",
    "handle_phone_notification",
    "hypr_windows",
    "is_safe_open_target",
    "json_dumps",
    "launch_scrcpy",
    "list_directory",
    "list_macros",
    "maybe_autoconnect_adb",
    "media_art",
    "media_control",
    "media_state",
    "move_cursor_normalized",
    "pair_wireless_adb",
    "phone_notifications",
    "phone_app_versions",
    "phone_ping",
    "phone_send_clipboard",
    "phone_share_file",
    "phone_status",
    "pushed_file",
    "pushed_file_transfer",
    "queue_phone_action",
    "queue_phone_dismiss",
    "queue_phone_open",
    "queue_phone_reply",
    "resolve_notification_target",
    "split_notification_ref",
    "read_clipboard",
    "read_clipboard_item",
    "resolve_monitor",
    "safe_user_path",
    "save_incoming_file",
    "save_macro",
    "screenshot_jpeg",
    "setup_uinput_permission",
    "start_desktop_audio_stream",
    "system_info",
    "pushes_waiting",
    "take_pending_pushes",
    "theme_palette",
    "top_processes",
    "uinput_status",
    "update_phone",
    "wait_for_media_change",
    "wait_phone_commands",
    "window_action",
    "select_clipboard_entry",
    "write_clipboard",
    "write_clipboard_media",
    "xdg_open",
]
