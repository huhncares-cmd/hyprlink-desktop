# hyprlink-desktop

Desktop daemon and CLI for [HyprLink](https://github.com/huhncares-cmd/hyprlink) — a self-hosted HTTPS/TLS bridge between a Hyprland Wayland desktop and an Android phone.

Runs standalone on any Hyprland setup (both classic `hyprland.conf` and Hyprland 0.55+ Lua configs) without requiring custom dotfiles or a specific status bar.

## What it provides

- **Input & Macro Pad**: Virtual mouse, trackpad, scroll, keyboard (`/dev/uinput`), Hyprland window/workspace management, and configurable macros.
- **Live Screen & Desktop Audio**: Low-latency MJPEG screen stream (`grim`) and raw PCM desktop audio stream (`parecord` / `pw-record`).
- **Clipboard Sync**: Wayland `wlr-data-control` clipboard bridge for text, images, and copied files (ignores password-manager entries marked with `x-kde-passwordManagerHint`).
- **Remote Terminal & File Browser**: Real PTY login shell sessions and scoped home-directory file browsing/transfers (`~/Downloads/HyprLink`).
- **Phone Notifications & scrcpy**: Mirrors Android notifications with clickable quick actions (reply, mark as read, archive, dismiss), extracts 2FA OTP codes, and launches apps on the desktop via Wireless ADB + `scrcpy`.
- **Media & Display**: MPRIS track status/art (`playerctl`), PipeWire volume (`wpctl`), and laptop backlight control (`systemd-logind` / `brightnessctl`).
- **Optional Hooks**: Wire an external AI assistant, calendar script, palette file, or custom shell actions in `~/.config/hyprlink/config.json`. Everything else stays disabled by default.

## Security model

1. **TLS with certificate pinning**: On first start, `hyprlink` generates a self-signed EC P-256 certificate in `~/.local/share/hyprlink/tls/`. Plain HTTP requests on the same port receive a `308` redirect to HTTPS. The Android app pins the SHA-256 fingerprint on first login.
2. **Linux PAM authentication**: Signing in checks your local Linux account via `libpam.so.0` (with `unix_chkpwd` fallback) and issues a signed HMAC session token. Failed attempts are rate-limited per IP and globally.
3. **Hardware-backed 2FA Vault**: Sensitive endpoints (PTY terminal, file access, screen/audio streaming, process termination, optional AI assistant) require a second unlock. The phone generates an EC P-256 key inside Android Keystore (gated by biometrics/device lock), requests pairing with a 6-digit verification code that must be approved on the desktop, and signs single-use server nonces to obtain short-lived vault tokens.

## Requirements

Required on Arch Linux:

```bash
sudo pacman -S python python-cryptography openssl
```

Optional (enable features as installed):

```bash
sudo pacman -S grim playerctl wireplumber libnotify scrcpy android-tools wofi wl-clipboard
```

For virtual mouse/keyboard input (`/dev/uinput`), make sure your user can write to `/dev/uinput` (usually via the `input` group and a udev rule):

```bash
echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee /etc/udev/rules.d/99-hyprlink-uinput.rules
sudo usermod -aG input "$USER"
sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput
```

## Installation

### From AUR (once published)

```bash
yay -S hyprlink-desktop-git
systemctl --user enable --now hyprlink.service
```

### Local install from source

```bash
git clone https://github.com/huhncares-cmd/hyprlink-desktop.git
cd hyprlink-desktop
python -m build --wheel --no-isolation
python -m installer --destdir="/" dist/*.whl  # or install into ~/.local
```

Or run directly without system installation:

```bash
mkdir -p ~/.local/bin
cat <<'EOF' > ~/.local/bin/hyprlink
#!/usr/bin/env python3
import sys
sys.path.insert(0, "/path/to/hyprlink-desktop")
from hyprlink_desktop.cli import main
main()
EOF
chmod +x ~/.local/bin/hyprlink
```

## Usage

```bash
hyprlink serve                    # Run HTTPS server (:8765) + UDP discovery (:8766) in foreground
hyprlink start                    # Start daemon in background
hyprlink stop                     # Stop and disable daemon
hyprlink status                   # Print connection URL, LAN IPs, TLS fingerprint, capabilities

hyprlink pair list                # List pending pairing requests
hyprlink pair approve <id>        # Approve a pairing request
hyprlink pair deny <id>           # Deny a pairing request
hyprlink devices list             # List paired phones
hyprlink devices revoke <id>      # Unpair a phone

hyprlink ai on | off | toggle     # Enable/disable optional AI assistant integration
hyprlink phone status             # Show connected phone status
hyprlink phone scrcpy             # Open phone screen via scrcpy
hyprlink clipboard list           # Show desktop clipboard history
```

When a pairing request arrives, `hyprlink` shows an interactive desktop notification (`Erlauben` / `Ablehnen`) with the 6-digit code, or runs your configured `pair_ui_cmd`.

## Optional configuration

Create `~/.config/hyprlink/config.json` only if you want to override defaults or attach external hooks:

```json
{
  "port": 8765,
  "hyprland_mode": "auto",
  "data_dir": "~/.local/share/hyprlink",
  "ai_enabled": false,
  "ai_agent": "~/.config/quickshell/ai-agent.py",
  "calendar_agent": "~/.config/quickshell/calendar-agent.py",
  "palette_path": "~/.config/quickshell/palette.json",
  "pair_ui_cmd": ["qs", "ipc", "call", "shell", "openPopup", "power"],
  "desktop_actions": {
    "toggle_theme": ["python3", "~/.config/quickshell/theme-sync.py", "toggle"]
  }
}
```

- `hyprland_mode`: `"auto"` (detects `hyprland.lua` vs `hyprland.conf`), `"lua"`, or `"classic"`.
- `ai_enabled`: toggle on/off at any time (`hyprlink ai off`). When disabled, `/api/v1/status` advertises `capabilities.ai = false` and the Android app hides the Assistant tab.

## License

MIT
