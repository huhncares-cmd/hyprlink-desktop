<p align="center">
  <img src="assets/hyprlink_icon.svg" width="88" height="88" alt="HyprLink icon">
</p>

<h1 align="center">hyprlink-desktop</h1>

<p align="center">
  Standalone HTTPS/TLS desktop daemon, native Qt6/QML desktop app, and CLI for Hyprland and the <a href="https://github.com/huhncares-cmd/hyprlink">HyprLink</a> Android app.
</p>

<p align="center">
  <code>Python 3</code> · <code>Qt6 / QML GUI</code> · <code>Built-in AI Assistant</code> · <code>Hyprland Lua &amp; Classic</code> · <code>TLS-Pinned</code> · <code>GPLv3</code>
</p>

---

Connect your Android phone directly to your Hyprland Linux desktop over your local network — no cloud relay, no trackers, no third-party servers. Includes a background `systemd --user` service, a native Qt6/QML desktop app (`hyprlink gui`) that automatically adapts to your desktop theme, a built-in standalone AI Assistant (OpenAI OAuth, OpenAI API, Gemini, Ollama/OpenRouter), interactive desktop notifications, and a full CLI.

> **Looking for the most seamless desktop experience?** Pair `hyprlink-desktop` with [`huhncares-cmd/dotfiles`](https://github.com/huhncares-cmd/dotfiles) for native Quickshell top-bar integration, inline notification replies, dynamic wallpaper palette sync across phone & desktop, calendar sync, and the local AI assistant sidebar. You can install just the Quickshell bar via `./stow_all.sh quickshell hyprlink`.

## Desktop & Mobile Preview

<table>
  <tr>
    <td width="54%" valign="top">
      <img src="assets/screenshots/desktop-gui.png" alt="HyprLink Desktop Qt6/QML companion app">
      <p align="center"><sub>Standalone Qt6 / QML desktop app (<code>hyprlink gui</code>) with automatic theme sync</sub></p>
    </td>
    <td width="46%" valign="top">
      <img src="assets/screenshots/desktop-notification.png" alt="Mirrored Android notification with clickable quick actions">
      <p align="center"><sub>Mirrored Android notifications with quick actions, inline reply &amp; 2FA OTP copy</sub></p>
    </td>
  </tr>
</table>

<table>
  <tr>
    <td width="20%" align="center">
      <img src="assets/screenshots/phone-control.png" alt="HyprLink Android app — Trackpad, Keyboard and Now Playing">
      <p><sub>Control · Trackpad &amp; Now Playing</sub></p>
    </td>
    <td width="20%" align="center">
      <img src="assets/screenshots/phone-macropad.png" alt="HyprLink Android app — Context-aware Macro Pad and Workspaces">
      <p><sub>Macro Pad · Workspaces &amp; Volume</sub></p>
    </td>
    <td width="20%" align="center">
      <img src="assets/screenshots/phone-files.png" alt="HyprLink Android app — Clipboard Sync and File Transfer">
      <p><sub>Files · Clipboard &amp; Transfers</sub></p>
    </td>
    <td width="20%" align="center">
      <img src="assets/screenshots/phone-pc.png" alt="HyprLink Android app — Live PTY Terminal and Quick Actions">
      <p><sub>PC · Live Terminal &amp; Actions</sub></p>
    </td>
    <td width="20%" align="center">
      <img src="assets/screenshots/phone-assistant.png" alt="HyprLink Android app — AI Assistant">
      <p><sub>Assistant · AI Chat</sub></p>
    </td>
  </tr>
</table>

## Architecture

```mermaid
flowchart LR
    Phone["HyprLink Android App\n(F-Droid)"] <-->|"HTTPS :8765 (TLS-pinned)\nUDP :8766 (LAN Discovery)"| Daemon["hyprlink-desktop\nDaemon · Qt6/QML GUI · CLI"]

    subgraph Core ["Standalone Desktop Bridge"]
        Daemon --> Input["/dev/uinput Mouse & Keyboard\n+ Hyprland Lua / Classic Dispatch"]
        Daemon --> Stream["grim MJPEG Screen Stream\n+ PipeWire Audio Stream"]
        Daemon --> Clip["wlr-data-control Clipboard\nText, Images & Files"]
        Daemon --> Term["PTY Login Shell\n+ Scoped File Browser"]
        Daemon --> PhoneOps["Phone Notifications, 2FA OTP,\nQuick Actions, Wireless ADB & scrcpy"]
    end

    subgraph Dotfiles ["Dotfiles Hooks (~/.config/hyprlink/config.json)"]
        Daemon -.->|"connected via dotfiles"| Ext["Quickshell Bar · AI Sidebar\nCalendar · Wallpaper Palette"]
    end
```

## Features

| Category | Capabilities |
|---|---|
| **Desktop GUI & System Tray** | Native Qt6 / QML studio app (`hyprlink gui`) that auto-syncs with your desktop theme (Quickshell, pywal, KDE, XDG Portal), featuring Overview, searchable Clipboard, full standalone AI Assistant (sessions, credentials, OAuth, memory), and Settings — plus a native `StatusNotifierItem` system-tray icon |
| **Input & Control** | Virtual `/dev/uinput` mouse, touchpad, scroll, and keyboard; Hyprland window/workspace control (auto-detects `hyprland.lua` vs `hyprland.conf`); custom Macro Pad profiles |
| **Live Screen & Audio** | Low-latency MJPEG desktop stream via `grim` (per-monitor or focused output) and raw PCM desktop audio capture via PipeWire |
| **Clipboard Bridge** | Native Wayland `wlr-data-control` reader/writer for text, images, and copied files; automatically ignores password-manager secrets (`x-kde-passwordManagerHint`) |
| **Terminal & Files** | Real PTY login shell sessions with reconnect replay buffer; scoped `$HOME` file browser and transfers (`~/Downloads/HyprLink`) blocking sensitive credential paths |
| **Phone Bridge** | Notification mirroring, quick actions, inline reply, 2FA OTP extraction, Wireless ADB auto-connect, `scrcpy` app launch, and Find My Phone ping |
| **Media & Display** | MPRIS metadata & album art (`playerctl`), PipeWire volume (`wpctl`), and built-in `systemd-logind` / `brightnessctl` backlight control |

## Security model

1. **TLS with certificate pinning**: Generates a self-signed EC P-256 certificate in `~/.local/share/hyprlink/tls/`. Plain HTTP requests receive a `308` redirect to HTTPS.
2. **Linux PAM login**: Authenticates against your real Linux user account via `libpam.so.0` (with `unix_chkpwd` fallback) and issues HMAC-signed session tokens with per-IP and global rate limiting.
3. **Hardware-backed 2FA Vault**: Sensitive routes (terminal, files, screen/audio streaming, process termination, AI) require a paired phone with an Android Keystore EC P-256 key. Pairing displays a 6-digit verification code that must be approved directly on the desktop (via `hyprlink gui`, desktop notification, or `hyprlink pair approve <id>`).

## Installation

### Arch Linux (AUR)

Install `hyprlink-desktop` with `yay` — all runtime and Qt6/QML GUI dependencies are handled automatically:

```bash
yay -S hyprlink-desktop
systemctl --user enable --now hyprlink.service
```

Launch the desktop app from your application launcher (**HyprLink**) or run `hyprlink gui`.

### Android App

Install [**HyprLink**](https://github.com/huhncares-cmd/hyprlink) on your phone via **F-Droid**. Open the app on the same Wi-Fi network — it discovers your desktop automatically over LAN UDP (`:8766`).

### `/dev/uinput` permission (virtual mouse & keyboard)

Installed automatically by the AUR package via a `systemd-logind` `uaccess` udev rule (`70-hyprlink-uinput.rules`) — no `usermod` or re-login required. If you install manually from source, click **Enable Input** in `hyprlink gui` (or run `hyprlink setup-uinput`).

## CLI reference

```bash
hyprlink gui                      # Launch the Qt6 / QML desktop app
hyprlink serve                    # Run HTTPS server (:8765) + UDP discovery (:8766) in foreground
hyprlink start | stop | restart   # Manage background daemon
hyprlink status                   # Print URL, LAN IPs, TLS fingerprint, paired devices, capabilities

hyprlink pair list                # Show pending phone pairing requests
hyprlink pair approve <id>        # Approve pairing request
hyprlink pair deny <id>           # Deny pairing request
hyprlink devices list             # List paired devices
hyprlink devices revoke <id>      # Unpair a device

hyprlink ai on | off | toggle     # Show or hide the AI Assistant tab on the phone (off by default)
hyprlink phone status | scrcpy    # Connected phone info or launch scrcpy
hyprlink clipboard list           # Desktop clipboard history
```

## Dotfiles integration hooks (`~/.config/hyprlink/config.json`)

Standalone `hyprlink-desktop` needs no config file and keeps the AI Assistant tab hidden by default. The hooks below connect `hyprlink-desktop` with [`huhncares-cmd/dotfiles`](https://github.com/huhncares-cmd/dotfiles) (stowed via `./stow_all.sh quickshell hyprlink`) to integrate the Quickshell bar, live wallpaper palette sync, calendar, and local AI sidebar:

```json
{
  "port": 8765,
  "hyprland_mode": "auto",
  "tray_icon": false,
  "ai_enabled": false,
  "ai_agent": "$HOME/.config/quickshell/ai-agent.py",
  "calendar_agent": "$HOME/.config/quickshell/calendar-agent.py",
  "palette_path": "$HOME/.config/quickshell/palette.json",
  "pair_ui_cmd": ["qs", "ipc", "call", "shell", "openPopup", "power"],
  "desktop_actions": {
    "toggle_theme": ["python3", "$HOME/.config/quickshell/theme-sync.py", "toggle"]
  }
}
```

## Seamless Hyprland + Quickshell integration (`dotfiles`)

Pair `hyprlink-desktop` with [`huhncares-cmd/dotfiles`](https://github.com/huhncares-cmd/dotfiles) (install just the bar via `./stow_all.sh quickshell hyprlink`) to embed HyprLink directly into your top bar, reply to phone messages inline on desktop toasts, sync wallpaper Material-You themes across phone & desktop, and unlock the docked AI Assistant sidebar:

<table>
  <tr>
    <td width="50%">
      <img src="assets/screenshots/dotfiles-system.png" alt="Quickshell System Popup with integrated HyprLink controls">
      <p align="center"><sub>Quickshell System Popup with integrated phone status, controls &amp; background app manager</sub></p>
    </td>
    <td width="50%">
      <img src="assets/screenshots/dotfiles-ai-sidebar.png" alt="Quickshell AI Assistant sidebar and Calendar popup">
      <p align="center"><sub>Docked AI Assistant sidebar (shared sessions with phone &amp; desktop) and Calendar popup</sub></p>
    </td>
  </tr>
</table>

## License

[GNU General Public License v3.0 or later (GPL-3.0-or-later)](LICENSE)
