"""Package version metadata.

The update check reads AUTH_PROTOCOL and MIN_APP_VERSION from this file of the newest release
tag (parsed with `ast`, never executed), so keep them plain literal assignments.
"""

VERSION = "2.3.0"
SERVICE_ID = "quickshell-ai-mobile-bridge"  # Kept for protocol backwards compatibility with HyprLink Android discovery
APP_NAME = "hyprlink-desktop"

# Pairing/auth protocol. A release that changes it needs desktop and app updated together.
AUTH_PROTOCOL = 2
# Oldest HyprLink Android release this desktop works with. Raising it in a release marks that
# release as "update desktop and app together" in the update check.
MIN_APP_VERSION = "2.3.0"
# Oldest desktop release the current app line expects (mirrors kMinDesktopVersion in the app).
MIN_DESKTOP_FOR_APP = "2.3.0"
