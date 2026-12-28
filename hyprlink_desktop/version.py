"""Package version metadata.

The update check reads AUTH_PROTOCOL and MIN_APP_VERSION from this file of the newest release
tag (parsed with `ast`, never executed), so keep them plain literal assignments.
"""

VERSION = "3.3.0"
SERVICE_ID = "quickshell-ai-mobile-bridge"  # Kept for protocol backwards compatibility with HyprLink Android discovery
APP_NAME = "hyprlink-desktop"

# Released apps, desktops and shells of different ages have to keep working together: only add
# routes and fields, never remove or change them. tests/test_compat.py holds what released versions
# rely on. If a break cannot be avoided, raise the numbers below: then both sides say so at every
# start until they fit again.

# Pairing/auth protocol. A release that changes it needs desktop and app updated together, so
# MIN_APP_VERSION has to go up with it.
AUTH_PROTOCOL = 2
# Oldest HyprLink Android release this desktop works with. Raising it in a release marks that
# release as "update desktop and app together" in the update check.
MIN_APP_VERSION = "2.3.0"
# Oldest desktop release the current app line expects (mirrors kMinDesktopVersion in the app).
MIN_DESKTOP_FOR_APP = "2.3.0"
