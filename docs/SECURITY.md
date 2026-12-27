# HyprLink Security Architecture

HyprLink is designed to be a powerful LAN desktop companion for Hyprland without exposing Linux account credentials over the network or letting a stolen/revoked device access sensitive desktop capabilities.

---

## 1. Threat Model & Network Trust Model

- **Default listen address (`0.0.0.0:8765`):** HyprLink intentionally listens on the local network so your smartphone can connect over Wi-Fi or VPN/Tailscale. You can optionally bind to a specific interface IP (such as a Tailscale IP or `127.0.0.1`) in **Desktop Settings → Security & Network → Listen Address**.
- **Transport security:** Every connection uses HTTPS (TLS 1.2+) with an automatically generated EC P-256 certificate. The Android app **never** performs blind TOFU acceptance; the certificate SHA-256 fingerprint is transferred out-of-band via the desktop's pairing QR code and strictly pinned before the first HTTPS request. Both Dart (`HyprApiClient`) and Kotlin (`BridgeHttp`) fail closed on non-`https://` URLs, missing pins, and HTTP redirects.
- **Minimal unauthenticated surface:** `GET /api/v1/health` returns only liveness and protocol version (no Linux username, LAN IPs, or capability dump). Unauthenticated `GET /apk` has been removed (signed release APKs are published via GitHub Releases). Plain HTTP requests receive a `308` redirect to HTTPS with strict `Host` and path validation; UDP discovery binds to the configured listen address and is disabled on loopback.
- **Firewall recommendation:** Restrict TCP port `8765` (and optional UDP discovery port `8766`) to trusted home/VPN subnets on untrusted public networks.
- **Local `/dev/uinput` scope:** The optional `70-hyprlink-uinput.rules` udev rule uses `TAG+="uaccess"` (granting access only to the active console seat, not world-writable `0666` or an `input` group). Note that on a standard Linux desktop, any unsandboxed process running as the active user can still open `/dev/uinput` to inject synthetic input events.

---

## 2. Cryptographic QR Pairing (Protocol v2)

Linux password authentication has been completely removed from network login and pairing.

1. On the desktop (`HyprLink GUI → Overview → Pair Phone` or `hyprlink pair qr`), the daemon creates a short-lived (**180 s**), **single-use** 256-bit `pair_token` and encodes it with the desktop's LAN URLs and TLS certificate SHA-256 fingerprint into a QR code (`hyprlink://pair?v=2&...`).
2. The Android app scans the QR code using 100% FLOSS native CameraX + Apache-2.0 ZXing (zero Google Play / MLKit blobs) and immediately pins the desktop certificate fingerprint.
3. Android generates **two independent EC P-256 key pairs** inside `AndroidKeyStore`:
   - **Device Key** (`hyprlink_device_key_v2`, non-biometric): authenticates the device for regular API sessions and silent reconnects.
   - **Vault Key** (`hyprlink_vault_key_v2`, biometric-bound): strictly protected by `BiometricPrompt` (`AUTH_BIOMETRIC_STRONG | AUTH_DEVICE_CREDENTIAL`) and invalidated if new biometrics are enrolled.
4. Both keys' public components and detected `KeyInfo` hardware security levels (`StrongBox`, `TEE`, or `Software`) are submitted to `POST /api/v1/pair/complete`, immediately consuming the single-use `pair_token`.
5. Both devices **independently** derive the same deterministic 6-digit verification code from `(pair_token || device_pub || vault_pub || cert_der)` — Android verifies the desktop response against its locally computed transcript and aborts on any mismatch. The user explicitly clicks **Approve** on the desktop after confirming the codes match.
6. The desktop stores the device's independent public keys in `paired-devices.json` (`0600`) and hands over the initial per-device session token once via a secret poll token.

---

## 3. Separate Device Authentication & Vault Authentication

- **Device Authentication (`POST /api/v1/auth/challenge` + `POST /api/v1/auth/device`):** Uses `purpose="device"` challenges verified exclusively against `device_public_key`. Issues opaque high-entropy `hl_dev_...` tokens (7-day lifetime, seamless silent Device Key re-authentication on expiry by the app and its background services, see §5) stored as SHA-256 hashes in server-side `sessions.json` (`0600`).
- **Global session sign-out vs. device revocation:** `POST /api/v1/auth/logout` with `{"everywhere": true}` acts as an intentional fast panic-logout: any paired device can immediately invalidate **all** active regular sessions, Vault sessions, and remote terminals across every paired device without deleting paired identities; permanent device unpairing always requires `POST /api/v1/vault/revoke` (`vault_always`) or Desktop Settings. *Design decision:* this deliberately needs no Vault. The action can only take access away (no data is returned and no privilege is gained), paired devices keep their identity and silently re-authenticate with their device key, every use is written to the audit log, and all paired devices belong to the one desktop user who approved them. Requiring the Vault would block the panic button exactly when it matters (Vault locked, biometrics unavailable). The cost, interrupting other devices' terminal and Vault sessions, is accepted.
- **Vault Authentication (`POST /api/v1/vault/challenge` + `POST /api/v1/vault/unlock`):** Uses `purpose="vault"` challenges verified exclusively against `vault_public_key` after Android biometric confirmation. Issues opaque `hl_vlt_...` tokens strictly bound to the calling `device_id`, with:
  - Configurable maximum session lifetime (default **30 min**, configurable in Desktop Settings: `15m` / `30m` / `1h`)
  - Automatic inactivity lock (default **15 min**)
  - Monotonic `policy_epoch` binding — tightening any Vault policy or enabling Strict Vault immediately invalidates previously issued Vault sessions.

---

## 4. Centralized Policy Engine, Granular Vault & Strict Vault

Every HTTP endpoint, SSE/MJPEG stream, long-poll (`/api/v1/live`, `/api/v1/media/wait`, `/api/v1/phone/actions/wait`), and pending desktop push is governed by [`policy.py`](../hyprlink_desktop/policy.py):

- **Fail-closed routing & limits:** `@route()` requires explicit `access` and `capability` arguments (no implicit defaults), `strict_exempt=True` is restricted to a minimal `STRICT_EXEMPT_CAPABILITIES` allowlist verified at startup, unknown module names fail closed (`disabled` + `Vault required`), `/api/v1/auth/me`, `/api/v1/auth/device`, and `/api/v1/pair/status` omit desktop user details while Strict Vault is active and locked, and concurrent connections & JSON body sizes are strictly bounded.
- **No module fallback bypasses:** Dynamic endpoints (`/api/v1/desktop/action`, `/api/v1/input/mouse`, `/api/v1/clipboard`, `/api/v1/clipboard/media`) authorize strictly against the operation's actual target module (`media`, `workspaces`, `screen`, `trackpad`, `quick_actions`, `files`) and never fall back to another module when disabled or Vault-locked.
- **Granular per-module Vault permissions:** In **Desktop Settings → Modules**, each module (`trackpad`, `keyboard`, `macropad`, `workspaces`, `media`, `clipboard`, `files`, `terminal`, `quick_actions`, `screen`, `windows`, `scrcpy`, `notifications`, `ai`) has both an Enable switch and an inline Vault lock toggle (`󰌾` / `󰿆`). By default, `files`, `terminal`, `screen`, and `ai` require the Vault while everyday remote controls (`keyboard`, `trackpad`, `macropad`, `quick_actions`, `media`, `clipboard`, `notifications`) stay frictionless. Note that on an **unlocked** desktop, non-Vault `keyboard`/`macropad` input can still type into the active desktop session (e.g., launching a terminal via desktop keybindings); users who want strict biometric gating before *any* input reaches an unlocked desktop should enable **Strict Vault** or toggle Vault protection on `keyboard`/`trackpad`/`macropad`. *Design decision:* these input defaults are intentional. Remote keyboard/trackpad is the app's core feature, and a biometric prompt every Vault TTL would make it unusable. Every request still needs a paired device key, the device must be unlocked to use the app, and all modules that read data or run code directly (`files`, `terminal`, `screen`, `ai`) require the Vault. Macros are only stored on the desktop and executed by the app as ordinary `keyboard` input or a `desktop/action` call, which is authorized against its own target module, so the `macropad` module grants nothing beyond those.
- **Strict Vault ("Lock Everything"):** Global override in **Desktop Settings → Security & Network**. When enabled, **every** HyprLink endpoint, stream, live push, clipboard sync, and notification route requires an unlocked Vault session — overriding all individual module toggles. Only minimal `/api/v1/health`, QR pairing, Device Auth, and Vault Unlock remain reachable.
- **Live stream & PTY enforcement:** Active terminal SSE, MJPEG screen, PipeWire audio, long-poll waits, and AI SSE streams continuously re-validate device revocation, module enablement, and Vault validity via `policy.is_stream_authorized()` **without** extending the Vault inactivity timer. Terminal PTYs are bound to the owning `device_id` and terminated (`SIGHUP → SIGTERM → SIGKILL`) immediately on Vault lock, logout, device revocation (including from Desktop GUI, Tray, and CLI via local IPC), or daemon shutdown.
- **Clipboard & notification defaults:** Both remain enabled by default for seamless day-to-day use while strictly honoring granular Vault rules, Strict Vault override, password-manager sensitivity hints (`x-kde-passwordManagerHint` / `EXTRA_IS_SENSITIVE`), non-recorded 2FA OTP copies, private `0700`/`0600` clipboard media storage with `nosniff` + sandbox CSP, and physical blocking of `FLAG_LOCAL_ONLY` notifications unless explicitly opted in via Desktop Settings (`allow_local_only_notifications`).

---

## 5. Individual Device Revocation & Android Credential Storage

- **Instant per-device revocation:** Revoking one device (`Overview → Revoke` or `hyprlink devices revoke <id>`) deletes its record and immediately purges all regular sessions, all Vault sessions, and any pending challenges for that device — without affecting other paired devices.
- **Encrypted Android storage & in-memory Vault forwarding:** Background services (`DesktopMediaService`, `PhoneNotificationListener`, `BootReceiver`) never store Bearer tokens in plaintext `SharedPreferences`; Device Tokens are encrypted via `SecureStore` (AES-256-GCM backed by `AndroidKeyStore`). Active Vault tokens are kept **strictly in memory** (never persisted to disk) and forwarded via `X-Vault-Token` while unlocked; notifications received while the Vault is locked are coalesced briefly in memory (max 10 items, 10 min, removed immediately if dismissed on phone) and flushed once the user unlocks the Vault.
- **Background session renewal (`DeviceReauth`):** When the desktop answers `401` (session expired, "sign out everywhere"), the media and notification services run the same Device Key challenge-response as the app instead of silently stopping. They use only the non-biometric Device Key (never the Vault Key), only the pinned desktop (`BridgeHttp` refuses unpinned or non-HTTPS URLs), at most once per 20 s, and never after an intentional sign-out: an empty stored token means "signed out", and a token minted while the user signed out is revoked on the desktop instead of stored (compare-and-set under the same lock as sign-out). Only a `401`/`device_unknown` from the auth endpoints, meaning the device was revoked, wipes the stored credentials. Network errors and rate limits just back off.

---

## 6. AI Assistant Security Model

- **Conservative defaults:** `system_actions`, `memory_writes`, `screen_context`, and `attach_screenshot` all default to **`False`** and can only be enabled on the **Desktop** (remote Android clients can switch provider/model only).
- **Mandatory hash-bound command confirmation:** Every AI-generated shell command pauses and emits a per-ID confirmation request bound to `(approval_id, sha256(command))` across Desktop GUI, Android, and Quickshell. Commands containing ANSI/OSC escape sequences, unsafe control characters, or Unicode Bidi overrides are **rejected fail-closed** before confirmation or execution (guaranteeing exact WYSIWYS equivalence between displayed and executed commands). Decisions are written atomically with `O_CREAT | O_EXCL` so a rejection can never be overwritten, `execute_system_command()` atomically verifies and consumes a process-registered, HMAC-tagged, single-use `ApprovalProof`, and confirmation APIs strictly require a JSON boolean for `approved`.
- **Zero secrets in process argv:** All AI HTTP/SSE calls use Python `urllib.request` directly with redirects disabled and HTTPS enforced for remote endpoints (never `curl` subprocesses), transmitting Gemini keys via the `x-goog-api-key` header, passing chat prompts and memory payloads via stdin rather than argv, and validating model identifiers strictly.
- **Memory write authorization & permissions:** Both `<save_memory>` directives and native `save_memory` tool calls require `memory_writes = True` (and the `save_memory` tool schema is omitted unless enabled); overwriting an existing memory file requires explicit confirmation covering the full bounded content, symlinks inside `~/ai-memory` are ignored/rejected on read, write, and delete, fenced code blocks are excluded from text tool parsing, `~/ai-memory` is enforced at mode `0700`, and all `.md` files are tightened to mode `0600`.
- **AI writes vs. manual edits:** `memory_writes` governs only what the *model* may persist. Manual note edits from a paired phone (`POST /api/v1/memory`, `POST /api/v1/memory/delete`) are explicit user actions, are not affected by that flag, and are classified `vault_always`: they require an unlocked Vault even when the AI module itself is configured without Vault, because every note is injected into future prompts. The local desktop GUI and Quickshell sidebar edit memory through local IPC.
- **OpenAI OAuth PKCE:** `OPENAI_CLIENT_ID` is a public RFC 7636 PKCE client identifier (not a secret; overridable via `OPENAI_OAUTH_CLIENT_ID`). External `~/.codex/auth.json` reuse requires a regular non-symlink file owned by the current user with no group/other permissions (`0600`).
- **Prompt injection defense:** System prompts and `<untrusted_memory>` delimiters mark desktop context, window titles, loaded memories, and screenshots as untrusted data. Loaded memories are always sent in the `user` turn, never in the privileged `system` role, for every provider (OpenAI-compatible, Gemini, Codex). Real enforcement happens at the mandatory confirmation and authorization layers.

---

## 7. Scoped Rate Limiting (Anti-DoS)

Rate limiting in `security.RateLimiter` is strictly isolated per `(operation, ip)` and `(operation, device_id)` with bounded memory eviction and **no global lockout counter** — preventing an attacker from exhausting a shared budget to lock out legitimate paired devices.

Connection slots are limited as well: 64 in total, 16 per address, and at most 32 for addresses from which no paired phone has signed in during the last 24 hours. A few hosts in the LAN therefore cannot lock out a phone that is already known, nor the local desktop. A phone that gets a new address in the middle of such a flood does have to compete for the 32 shared slots.

## 8. Outbound Connections & Update Check

The bridge itself never initiates connections to the internet. The only outbound requests come from the **opt-out update check** in the desktop app and tray (`hyprlink_desktop/updates.py`):

- At most once per 24 h by itself (shared cache with a cross-process lock; offline it stays silent and retries after 3 h), or when the user clicks *Check now*: `GET https://api.github.com/repos/huhncares-cmd/hyprlink-desktop/releases/latest` and `GET https://raw.githubusercontent.com/.../<tag>/hyprlink_desktop/version.py`. With the `hyprlink-shell` dotfiles in use, also `GET https://api.github.com/repos/huhncares-cmd/hyprlink-shell/releases/latest`; their installed version is read from a local file and never sent.
- Certificate verification on, **no redirects**, 256 KiB response cap, a generic `hyprlink-desktop/<version>` User-Agent; no device IDs, hostnames or usage data are sent.
- Only published, stable releases with a strict `vX.Y.Z` tag count. The fetched `version.py` is parsed with `ast` for three literal constants (`VERSION`, `AUTH_PROTOCOL`, `MIN_APP_VERSION`) and **never executed**. Nothing is downloaded or installed; *View* opens only a GitHub release URL built from validated version strings.
- **Settings → Check for updates automatically** turns it off (`"update_check": false`). After that only *Check now* makes these requests.

Paired phones report their app version (`app_version`, strict `x.y.z`, stored per paired device and capped at 8) on `/api/v1/live` and `/api/v1/media/wait`. `/api/v1/live` returns `desktop_version`, `auth_protocol` and `min_app_version` to authenticated devices only, so both sides can warn about mismatches. Unknown versions (older apps or desktops) are never treated as a mismatch.

## 9. Local Process & Helper Hardening

- **No private content in process arguments:** `/proc/<pid>/cmdline` is readable for every local user. Notifications (messages, 2FA codes, pairing requests) and KDE Connect pushes therefore go over the D-Bus session bus (`session_bus.py`, needs `python-gobject`), never through `notify-send` or `kdeconnect-cli` arguments. Without `python-gobject` a notification only says that something arrived. Reply texts from Quickshell use `hyprlink --phone-reply-stdin`, the reply dialog reads its context from a private `0600` file and returns the text over a pipe (not the system journal), and `clipboard_set_cmd` gets the text on stdin. Exceptions: file names and links that are opened (`xdg-open`) or pushed over ADB, the app name in window titles and fallback reply dialogs, and `--phone-reply KEY TEXT` when typed by hand.
- **Notification markup:** Message text is escaped when the notification server renders markup, so a message cannot inject links or images.
- **Desktop pushes are addressed:** Clipboard, file and ring pushes are queued for one phone (the only paired one, otherwise the one that was in contact last). With several ADB devices attached, files are only pushed to the one that matches the paired phone.
- **Tokens only in headers or the request body:** The bridge ignores tokens in URLs.
- **Audit log:** `shell-audit.log` (`0600`) is rotated at 4 MiB and keeps one previous file.
- **TLS certificate:** New installs get a plain server certificate (`CA:FALSE`). Existing certificates stay as they are, because paired phones pin their fingerprint.

- **Remote terminal isolation:** Each PTY shell runs in its own session with the PTY as controlling terminal (`setsid --ctty`, falling back to `start_new_session`). The daemon waits until the child really leads its own session before it ever signals the process group, and refuses to `killpg` its own group, so ending a terminal can never signal the bridge.
- **`hyprlink stop`:** Before signalling, the PID from the state file is checked to be a bridge process of the same user (`/proc` uid and argv). The signal is sent through a `pidfd`, so a recycled PID is never hit.
- **scrcpy phone mirror:** So the mirror does not freeze when the phone's normal screen timeout runs out on battery, scrcpy runs with `--screen-off-timeout=600`. The phone's scrcpy server restores the previous value when the mirror ends, even if the client is killed. The phone still locks itself after 10 minutes without input (scrcpy input counts as activity). The mirror never bypasses the phone lock screen: there is no virtual display and no automatic unlock, and a phone that is locked stays locked until it is unlocked (also possible through the mirror). It is not started while the desktop is locked. A watcher ends it as soon as the desktop locks (`hyprlock` or logind `LockedHint`), and `--power-off-on-close` turns the phone screen off when the mirror closes, which locks the phone again.
- **Wayland clipboard helpers:** Packaged installs use root-owned, non-writable `wl-clip-*` helpers from `/usr/lib/hyprlink-desktop/` (built during `makepkg`). Only when they are missing (git checkout) are helpers compiled into the private per-user cache, keyed by the SHA-256 of their source.
- **Reproducible Android builds:** The app pins Flutter (`pubspec.yaml`) and the NDK, and CI, release workflow and the F-Droid recipe all read the same pins, so F-Droid can verify the GitHub release APK byte for byte (`AllowedAPKSigningKeys`).
