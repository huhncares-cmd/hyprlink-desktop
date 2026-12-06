<p align="center">
  <img src="assets/hyprlink_icon.svg" width="88" height="88" alt="HyprLink icon">
</p>

<h1 align="center">hyprlink-desktop</h1>

<p align="center">
  Standalone HTTPS/TLS desktop bridge and CLI for Hyprland and the <a href="https://github.com/huhncares-cmd/hyprlink">HyprLink</a> Android app.
</p>

<p align="center">
  <code>Python 3</code> · <code>Hyprland Lua &amp; Classic</code> · <code>TLS-Pinned</code> · <code>Linux PAM + EC P-256 Vault</code> · <code>MIT</code>
</p>

---

Runs as a lightweight headless daemon (`systemd --user` or `hyprlink start`) with interactive desktop notifications and a clean CLI — works on any Hyprland setup without custom dotfiles or a specific status bar.

## Architecture

```mermaid
flowchart LR
    Phone["HyprLink Android App"] <-->|"HTTPS :8765 (TLS-pinned)\nUDP :8766 (LAN Discovery)"| Daemon["hyprlink-desktop\nCLI: hyprlink"]

    subgraph Core ["Standalone Core (works out of the box)"]
        Daemon --> Input["/dev/uinput Mouse & Keyboard\n+ Hyprland Lua / Classic Dispatch"]
        Daemon --> Stream["grim MJPEG Screen Stream\n+ PipeWire Audio Stream"]
        Daemon --> Clip["wlr-data-control Clipboard\nText, Images & Files"]
        Daemon --> Term["PTY Login Shell\n+ Scoped File Browser"]
        Daemon --> PhoneOps["Phone Notifications, 2FA OTP,\nQuick Actions, Wireless ADB & scrcpy"]
    end

    subgraph Hooks ["Optional Hooks (~/.config/hyprlink/config.json)"]
        Daemon -.->|"optional"| Ext["Custom AI Agent · Calendar\nWallpaper Palette · Shell Popups"]
    end
```

## Desktop notifications in action

Incoming Android notifications appear natively via Freedesktop Notifications (`notify-send --action`) with clickable quick actions — reply inline, mark as read, copy extracted 2FA OTP codes, or open the exact chat directly on the desktop via `scrcpy`:

<p align="center">
  <img src="assets/notification-toast.png" alt="Interactive HyprLink notification toast on desktop" width="460">
</p>

## Features

| Category | Capabilities |
|---|---|
| **Input & Control** | Virtual `/dev/uinput` mouse, touchpad, scroll, and keyboard; Hyprland window/workspace control (auto-detects `hyprland.lua` vs `hyprland.conf`); custom Macro Pad profiles |
| **Live Screen & Audio** | Low-latency MJPEG desktop stream via `grim` (per-monitor or focused output) and raw PCM desktop audio capture via `parecord` / `pw-record` |
| **Clipboard Bridge** | Native Wayland `wlr-data-control` reader/writer for text, images, and copied files; automatically ignores password-manager secrets (`x-kde-passwordManagerHint`) |
| **Terminal & Files** | Real PTY login shell sessions with reconnect replay buffer; scoped `$HOME` file browser and transfers (`~/Downloads/HyprLink`) blocking sensitive credential paths |
| **Phone Bridge** | Notification mirroring, quick actions, 2FA OTP extraction, Wireless ADB auto-connect, `scrcpy` app launch, Find My Phone ping |
| **Media & Display** | MPRIS metadata & album art (`playerctl`), PipeWire volume (`wpctl`), built-in `systemd-logind` / `brightnessctl` backlight control |

## Security model

1. **TLS with certificate pinning**: Generates a self-signed EC P-256 certificate in `~/.local/share/hyprlink/tls/`. Plain HTTP requests receive a `308` redirect to HTTPS.
2. **Linux PAM login**: Authenticates against your real Linux user account via `libpam.so.0` (with `unix_chkpwd` fallback) and issues HMAC-signed session tokens with per-IP and global rate limiting.
3. **Hardware-backed 2FA Vault**: Sensitive routes (terminal, files, screen/audio streaming, process termination, optional AI) require a paired phone with an Android Keystore EC P-256 key. Pairing displays a 6-digit verification code that must be approved on the desktop (`Erlauben` / `Ablehnen` notification or `hyprlink pair approve <id>`).

## Installation

### Arch Linux (AUR / PKGBUILD)

```bash
# Required runtime packages
sudo pacman -S python python-cryptography openssl

# Optional feature packages
sudo pacman -S grim playerctl wireplumber libnotify scrcpy android-tools wofi wl-clipboard
```

Build and install using the included [`packaging/aur/PKGBUILD`](packaging/aur/PKGBUILD), or install via `yay` once published:

```bash
yay -S hyprlink-desktop-git
systemctl --user enable --now hyprlink.service
```

### Local install from source

```bash
git clone https://github.com/huhncares-cmd/hyprlink-desktop.git
cd hyprlink-desktop
python -m build --wheel --no-isolation
python -m installer --destdir="/" dist/*.whl
```

### `/dev/uinput` permission (for virtual mouse & keyboard)

```bash
echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee /etc/udev/rules.d/99-hyprlink-uinput.rules
sudo usermod -aG input "$USER"
sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput
```

## CLI reference

```bash
hyprlink serve                    # Run HTTPS server (:8765) + UDP discovery (:8766) in foreground
hyprlink start | stop | restart   # Manage background daemon
hyprlink status                   # Print URL, LAN IPs, TLS fingerprint, paired devices, capabilities

hyprlink pair list                # Show pending phone pairing requests
hyprlink pair approve <id>        # Approve pairing request
hyprlink pair deny <id>           # Deny pairing request
hyprlink devices list             # List paired devices
hyprlink devices revoke <id>      # Unpair a device

hyprlink ai on | off | toggle     # Show or hide the optional AI Assistant tab on the phone
hyprlink phone status | scrcpy    # Connected phone info or launch scrcpy
hyprlink clipboard list           # Desktop clipboard history
```

Example `hyprlink status` output:

```json
{
  "ok": true,
  "version": "1.0.0",
  "running": true,
  "port": 8765,
  "base_url": "https://192.168.1.42:8765",
  "cert_sha256": "16:C3:67:B9:...",
  "paired_devices": 1,
  "capabilities": { "ai": false, "ai_available": false, "calendar": false, "theme_sync": false },
  "hyprland_mode": "classic"
}
```

## Optional hooks (`~/.config/hyprlink/config.json`)

Standalone users do not need a config file. If you want to wire a custom bar, palette, calendar, or AI assistant:

```json
{
  "port": 8765,
  "hyprland_mode": "auto",
  "ai_enabled": true,
  "ai_agent": "$HOME/.config/quickshell/ai-agent.py",
  "calendar_agent": "$HOME/.config/quickshell/calendar-agent.py",
  "palette_path": "$HOME/.config/quickshell/palette.json",
  "pair_ui_cmd": ["qs", "ipc", "call", "shell", "openPopup", "power"],
  "desktop_actions": {
    "toggle_theme": ["python3", "$HOME/.config/quickshell/theme-sync.py", "toggle"]
  }
}
```

## License

[MIT](LICENSE)
