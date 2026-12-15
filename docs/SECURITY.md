# HyprLink Security Architecture

HyprLink is designed to be a powerful LAN desktop companion for Hyprland without exposing Linux account credentials over the network or letting a stolen/revoked device access sensitive desktop capabilities.

---

## 1. Threat Model & Network Trust Model

- **Default listen address (`0.0.0.0:8765`):** HyprLink intentionally listens on the local network so your smartphone can connect over Wi-Fi or VPN/Tailscale. You can optionally bind to a specific interface IP (such as a Tailscale IP or `127.0.0.1`) in **Desktop Settings → Security & Network → Listen Address**.
- **Transport security:** Every connection uses HTTPS (TLS 1.2+) with an automatically generated EC P-256 certificate. The Android app **never** performs blind TOFU acceptance; the certificate SHA-256 fingerprint is transferred out-of-band via the desktop's pairing QR code and strictly pinned before the first HTTPS request.
- **Minimal unauthenticated surface:** `GET /api/v1/health` returns only liveness and protocol version (no Linux username, LAN IPs, or capability dump). Plain HTTP requests receive a `308` redirect to HTTPS.
- **Firewall recommendation:** Restrict TCP port `8765` (and optional UDP discovery port `8766`) to trusted home/VPN subnets on untrusted public networks.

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

- **Device Authentication (`POST /api/v1/auth/challenge` + `POST /api/v1/auth/device`):** Uses `purpose="device"` challenges verified exclusively against `device_public_key`. Issues opaque high-entropy `hl_dev_...` tokens (7-day lifetime, seamless silent Device Key re-authentication on expiry) stored as SHA-256 hashes in server-side `sessions.json` (`0600`).
- **Global session sign-out vs. device revocation:** `POST /api/v1/auth/logout` with `{"everywhere": true}` immediately invalidates **all** active regular sessions and Vault sessions across every paired device without deleting paired identities; unpairing a device key requires `POST /api/v1/vault/revoke` (`vault_always`) or Desktop Settings.
- **Vault Authentication (`POST /api/v1/vault/challenge` + `POST /api/v1/vault/unlock`):** Uses `purpose="vault"` challenges verified exclusively against `vault_public_key` after Android biometric confirmation. Issues opaque `hl_vlt_...` tokens strictly bound to the calling `device_id`, with:
  - Configurable maximum session lifetime (default **30 min**, configurable in Desktop Settings: `15m` / `30m` / `1h`)
  - Automatic inactivity lock (default **15 min**)
  - Monotonic `policy_epoch` binding — tightening any Vault policy or enabling Strict Vault immediately invalidates previously issued Vault sessions.

---

## 4. Centralized Policy Engine, Granular Vault & Strict Vault

Every HTTP endpoint, SSE/MJPEG stream, long-poll (`/api/v1/live`, `/api/v1/media/wait`, `/api/v1/phone/actions/wait`), and pending desktop push is governed by [`policy.py`](../hyprlink_desktop/policy.py):

- **Fail-closed routing:** `@route()` requires explicit `access` and `capability` arguments (no implicit defaults), `strict_exempt=True` is restricted to a minimal `STRICT_EXEMPT_CAPABILITIES` allowlist verified at startup, and `/api/v1/auth/me` omits desktop user/UID/hostname while Strict Vault is active and locked.
- **No module fallback bypasses:** Dynamic endpoints (`/api/v1/desktop/action`, `/api/v1/input/mouse`) authorize strictly against the operation's actual target module (`media`, `workspaces`, `screen`, `trackpad`, `quick_actions`) and never fall back to another module when disabled or Vault-locked.
- **Granular per-module Vault permissions:** In **Desktop Settings → Modules**, each module (`trackpad`, `keyboard`, `macropad`, `workspaces`, `media`, `clipboard`, `files`, `terminal`, `quick_actions`, `screen`, `windows`, `scrcpy`, `notifications`, `ai`) has both an Enable switch and an inline Vault lock toggle (`󰌾` / `󰿆`).
- **Strict Vault ("Lock Everything"):** Global override in **Desktop Settings → Security & Network**. When enabled, **every** HyprLink endpoint, stream, live push, clipboard sync, and notification route requires an unlocked Vault session — overriding all individual module toggles. Only minimal `/api/v1/health`, QR pairing, Device Auth, and Vault Unlock remain reachable.
- **Live stream enforcement:** Active terminal SSE, MJPEG screen, PipeWire audio, and AI SSE streams continuously re-validate device revocation, module enablement, and Vault validity via `policy.is_stream_authorized()`.
- **Clipboard & notification defaults:** Both remain enabled by default for seamless day-to-day use while strictly honoring granular Vault rules, Strict Vault override, and immediate device revocation.

---

## 5. Individual Device Revocation & Android Credential Storage

- **Instant per-device revocation:** Revoking one device (`Overview → Revoke` or `hyprlink devices revoke <id>`) deletes its record and immediately purges all regular sessions, all Vault sessions, and any pending challenges for that device — without affecting other paired devices.
- **Encrypted Android storage & in-memory Vault forwarding:** Background services (`DesktopMediaService`, `PhoneNotificationListener`, `BootReceiver`) never store Bearer tokens in plaintext `SharedPreferences`; Device Tokens are encrypted via `SecureStore` (AES-256-GCM backed by `AndroidKeyStore`). Active Vault tokens are kept **strictly in memory** (never persisted to disk) and forwarded via `X-Vault-Token` while unlocked; notifications received while the Vault is locked are coalesced briefly in memory (max 10 items, 10 min, removed immediately if dismissed on phone) and flushed once the user unlocks the Vault.

---

## 6. AI Assistant Security Model

- **Conservative defaults:** `system_actions`, `memory_writes`, `screen_context`, and `attach_screenshot` all default to **`False`** and can only be enabled on the **Desktop** (remote Android clients can switch provider/model only).
- **Mandatory hash-bound command confirmation:** Every AI-generated shell command pauses and emits a confirmation request bound to `(approval_id, sha256(command))` across Desktop GUI, Android, and Quickshell. `execute_system_command()` atomically verifies and consumes a process-registered, HMAC-tagged, single-use `ApprovalProof` (rejecting fabricated, modified, expired, or replayed proofs), and confirmation APIs strictly require a JSON boolean for `approved`.
- **Memory write authorization & permissions:** Both `<save_memory>` directives and native `save_memory` tool calls require `memory_writes = True`. `~/ai-memory` is enforced at mode `0700` and all new and existing `.md` files are tightened to mode `0600`.
- **OpenAI OAuth PKCE:** `OPENAI_CLIENT_ID` is a public RFC 7636 PKCE client identifier (not a secret; overridable via `OPENAI_OAUTH_CLIENT_ID`). External `~/.codex/auth.json` reuse requires a regular non-symlink file owned by the current user with no group/other permissions (`0600`).
- **Prompt injection defense:** System prompts explicitly mark desktop context, window titles, and screenshots as untrusted data, while real enforcement happens at the mandatory confirmation and authorization layers.

---

## 7. Scoped Rate Limiting (Anti-DoS)

Rate limiting in `security.RateLimiter` is strictly isolated per `(operation, ip)` and `(operation, device_id)` with bounded memory eviction and **no global lockout counter** — preventing an attacker from exhausting a shared budget to lock out legitimate paired devices.
