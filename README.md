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

> **Looking for the most seamless desktop experience?** Pair `hyprlink-desktop` with [`hyprlink-shell`](https://github.com/huhncares-cmd/hyprlink-shell) for native Quickshell top-bar integration, inline notification replies, dynamic wallpaper palette sync across phone & desktop, calendar sync, and the docked AI Assistant sidebar.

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
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-control.png" alt="Control page: the trackpad fills the page, four panels at the bottom">
      <p><sub>Control</sub></p>
    </td>
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-sheet.png" alt="Control page with the keyboard panel open">
      <p><sub>Keys, macros, workspaces</sub></p>
    </td>
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-files.png" alt="Files page with the PC clipboard and the home folder">
      <p><sub>Clipboard and files</sub></p>
    </td>
  </tr>
  <tr>
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-pc.png" alt="PC page with a picture of the screen and quick actions">
      <p><sub>Screen and quick actions</sub></p>
    </td>
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-terminal.png" alt="Terminal of the PC on the phone">
      <p><sub>Terminal</sub></p>
    </td>
    <td width="33%" align="center">
      <img src="assets/screenshots/phone-assistant.png" alt="Assistant page asking before it runs a command">
      <p><sub>Assistant</sub></p>
    </td>
  </tr>
</table>

## Architecture

```mermaid
flowchart LR
    Phone["HyprLink Android App\n(Flutter + Kotlin)"] <-->|"HTTPS :8765 (TLS-pinned)\nUDP :8766 (LAN Discovery)"| Daemon["hyprlink-desktop\nDaemon · Qt6/QML GUI · CLI"]

    subgraph Core ["Standalone Desktop Bridge"]
        Daemon --> Input["/dev/uinput Mouse & Keyboard\n+ Hyprland Lua / Classic Dispatch"]
        Daemon --> Stream["grim MJPEG Screen Stream\n+ PipeWire Audio Stream"]
        Daemon --> Clip["wlr-data-control Clipboard\nText, Images & Files"]
        Daemon --> Term["PTY Login Shell\n+ Scoped File Browser"]
        Daemon --> PhoneOps["Phone Notifications, 2FA OTP,\nQuick Actions, Wireless ADB & scrcpy"]
    end

    subgraph Shell ["hyprlink-shell Hooks (~/.config/hyprlink/config.json)"]
        Daemon -.->|"connected via hyprlink-shell"| Ext["Quickshell Bar · AI Sidebar\nCalendar · Wallpaper Palette"]
    end
```

## Features

| Category | Capabilities |
|---|---|
| **Desktop GUI & System Tray** | Native Qt6 / QML app (`hyprlink gui`, Qt 6.7 or newer) in Material 3 style. It takes one colour from your desktop (Quickshell, pywal, KDE, XDG Portal) and computes the same palette as the phone app. Overview with replies and one-time codes from the phone, searchable clipboard, AI Assistant (chats, provider, memory) and settings, plus a native `StatusNotifierItem` system-tray icon |
| **Input & Control** | Virtual `/dev/uinput` mouse, touchpad, scroll, and keyboard; Hyprland window/workspace control (auto-detects `hyprland.lua` vs `hyprland.conf`); custom Macro Pad profiles |
| **Live Screen & Audio** | Low-latency MJPEG desktop stream via `grim` (per-monitor or focused output) and raw PCM desktop audio capture via PipeWire |
| **Clipboard Bridge** | Native Wayland `wlr-data-control` reader/writer for text, images, and copied files; automatically ignores password-manager secrets (`x-kde-passwordManagerHint`) |
| **Terminal & Files** | Real PTY login shell sessions with reconnect replay buffer; `$HOME` file browser (hidden files on request; HyprLink's own keys and sessions stay off-limits) and transfers (`~/Downloads/HyprLink`) |
| **Phone Bridge** | Notification mirroring, quick actions, replies (typed right inside the notification on KDE Plasma and swaync), 2FA OTP extraction, Wireless ADB auto-connect, `scrcpy` app launch, and Find My Phone ping |
| **Media & Display** | MPRIS metadata & album art (`playerctl`), PipeWire volume (`wpctl`), and built-in `systemd-logind` / `brightnessctl` backlight control |

## Security model

1. **Cryptographic QR Pairing (Zero Linux Passwords)**: Click **Show QR code** (or **Pair another phone**) in `hyprlink gui` (or run `hyprlink pair qr`) to display a short-lived, single-use QR code containing the desktop's LAN addresses, single-use pairing token, and EC P-256 TLS certificate SHA-256 fingerprint. The Android app strictly pins the certificate before its first request (zero blind TOFU), generates independent Android Keystore keys, and verifies a matching 6-digit confirmation code approved on the desktop.
2. **Two-Key Architecture & Individual Revocation**: Regular device sessions use a non-biometric **Device Key**, while Vault-protected features require a separate biometric-bound **Vault Key** with time-limited sessions. Revoking one device immediately invalidates every session and Vault permission of that device without affecting other paired devices.
3. **Granular Vault Policy & Strict Vault ("Lock Everything")**: Configure Vault protection per module in **Settings → Phone permissions**, or turn on **Always require fingerprint** (Strict Vault) to require biometric Vault authentication for every HyprLink endpoint, stream, live push, clipboard sync, and notification route without exception.
4. **AI Assistant Safeguards**: System commands, memory writes, screen context, and screenshot access are all disabled by default and desktop-authoritative. Every AI-generated shell command requires explicit hash-bound user confirmation before execution.

For full details on the threat model, protocol, and authorization pipeline, see [docs/SECURITY.md](docs/SECURITY.md).

## Installation

### Arch Linux (via `makepkg -si`)

Clone the repository and build/install the native Arch package with `makepkg -si` — it resolves all runtime and Qt6/QML GUI dependencies automatically, installs the `/dev/uinput` udev rule, and registers `hyprlink-desktop` cleanly in `pacman` (so you can inspect or uninstall it anytime via `pacman -R hyprlink-desktop`):

```bash
git clone https://github.com/huhncares-cmd/hyprlink-desktop.git
cd hyprlink-desktop/packaging/aur && makepkg -si
systemctl --user enable --now hyprlink.service
```

Launch the desktop app from your application launcher (**HyprLink**) or run `hyprlink gui`.

The package ships prebuilt, root-owned `wl-clip-*` Wayland clipboard helpers in `/usr/lib/hyprlink-desktop/` (built from the system `wlr-data-control` protocol during `makepkg`); running from a git checkout compiles them on first use instead.

### Updates & compatibility

Once a day the desktop app asks GitHub for the newest release of `hyprlink-desktop` and shows it in the Overview and the tray (*View*, *Later*, *Ignore this version*). If the [`hyprlink-shell`](https://github.com/huhncares-cmd/hyprlink-shell) dotfiles are in use, it looks for their newest release as well. Only published releases count, not tags or commits. The check sends no identifiers, follows no redirects, installs nothing, and can be turned off in **Settings → Check for updates automatically**; then only **Check now** makes a request. A release that changes the pairing protocol or raises the minimum app version is marked as important (update desktop and app together) and can only be postponed. Paired phones report their app version, so the desktop also warns when a phone's app is too old.

App, desktop and shell do not have to be updated together: a release only adds to the interface, so released apps from 2.3.0 on keep working. `tests/test_compat.py` holds what they rely on and fails if any of it disappears or changes. If a break cannot be avoided, `AUTH_PROTOCOL` and `MIN_APP_VERSION` go up, and app and desktop say so at every start until both fit again.

### Language

The desktop app, the tray menu and the notifications speak English and German. They follow the language set in hyprlink-shell, and without it the one of your system (`LC_ALL`, `LC_MESSAGES`, `LANG`, `LANGUAGE`); **Settings → Language** overrides both. Messages for a phone are sent in the language of its app. The command line and the logs are always English. German texts are in [`locale/de.json`](hyprlink_desktop/locale/de.json), with the English text as the key.

### Android App

Install the signed APK of [**HyprLink**](https://github.com/huhncares-cmd/hyprlink) from its latest [release](https://github.com/huhncares-cmd/hyprlink/releases), or build it from source (see its README). Open the app on the same Wi-Fi network — it discovers your desktop automatically over LAN UDP (`:8766`).

## CLI reference

```bash
hyprlink gui                      # Launch the Qt6 / QML desktop app
hyprlink serve                    # Run HTTPS server (:8765) + UDP discovery (:8766) in foreground
hyprlink start | stop | restart   # Manage background daemon
hyprlink status                   # Print URL, LAN IPs, TLS fingerprint, paired devices, capabilities

hyprlink pair qr                  # Generate a single-use QR pairing session
hyprlink pair list                # Show pending phone pairing requests
hyprlink pair approve <id>        # Approve pairing request
hyprlink pair deny <id>           # Deny pairing request
hyprlink devices list             # List paired devices & hardware security level
hyprlink devices revoke <id>      # Immediately revoke one device & all its sessions
hyprlink --vault-lock             # Lock all active Vault sessions immediately

hyprlink ai on | off | toggle     # Assistant in the desktop app, on the phone and in the bar (off by default)
hyprlink phone status | scrcpy    # Connected phone info or launch scrcpy
hyprlink clipboard list           # Desktop clipboard history
```

## Quickshell integration hooks (`~/.config/hyprlink/config.json`)

Standalone `hyprlink-desktop` needs no config file and keeps the AI Assistant disabled until toggled on in Settings; while it is off, neither the desktop app nor the phone nor the bar shows it. The hooks below connect `hyprlink-desktop` with [`hyprlink-shell`](https://github.com/huhncares-cmd/hyprlink-shell) (`./stow_all.sh quickshell hyprlink`) to integrate the Quickshell bar, live wallpaper palette sync, calendar, and docked AI sidebar.

When `config.json` is a symlink (as created by `stow`), HyprLink treats it as read-only: settings changed in the app, tray, CLI or from the phone (Vault policy, module toggles, bind address, …) are stored in `~/.config/hyprlink/config.local.json` (mode 0600), which overrides the linked file key by key. Runtime security state therefore never ends up in your dotfiles repository. All config writers share a cross-process lock.

If a settings file cannot be read (damaged, wrong permissions), HyprLink says so and keeps using the last readable state (`config.json.bak`). Without one everything stays locked. The damaged file is kept as `config.json.broken-<time>` when settings are changed.

```json
{
  "data_dir": "$HOME/.local/share/quickshell-ai",
  "runtime_dir": "$XDG_RUNTIME_DIR/quickshell-ai",
  "hyprland_mode": "auto",
  "tray_icon": false,
  "language": "auto",
  "calendar_agent": "$HOME/.config/quickshell/calendar-agent.py",
  "palette_path": "$HOME/.config/quickshell/palette.json",
  "theme_toggle": ["python3", "$HOME/.config/quickshell/theme-sync.py", "toggle"],
  "pair_ui_cmd": ["qs", "ipc", "call", "shell", "openPopup", "power"],
  "clipboard_get_cmd": ["qs", "ipc", "call", "shell", "getClipboard"],
  "desktop_actions": {
    "toggle_ai": ["qs", "ipc", "call", "shell", "toggleAiSidebar"],
    "toggle_calendar": ["qs", "ipc", "call", "shell", "toggleCalendar"],
    "toggle_wallpaper": ["qs", "ipc", "call", "shell", "toggleWallpaper"],
    "reload_bar": ["sh", "-c", "pkill -x quickshell; setsid -f quickshell >/dev/null 2>&1"]
  }
}
```

## Seamless Hyprland + Quickshell integration (`hyprlink-shell`)

Pair `hyprlink-desktop` with [`hyprlink-shell`](https://github.com/huhncares-cmd/hyprlink-shell) (`./stow_all.sh quickshell hyprlink`) to embed HyprLink directly into your top bar, reply to phone messages inline on desktop toasts, sync wallpaper Material-You themes across phone & desktop, and unlock the docked AI Assistant sidebar:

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

## AI disclosure

This project was developed with the help of AI assistants: **Claude** (Anthropic) and **Gemini** (Google) were used for writing and refactoring code, tests, security reviews and documentation. All work was directed by the maintainer and tested on real devices. If you find a bug or a security issue, please report it like any other.

## License

[GNU General Public License v3.0 or later (GPL-3.0-or-later)](LICENSE)

Bundled fonts: Google Sans Flex (SIL OFL 1.1) and the rounded Material Icons (CC BY 4.0), see [hyprlink_desktop/assets/fonts](hyprlink_desktop/assets/fonts/README.md).
