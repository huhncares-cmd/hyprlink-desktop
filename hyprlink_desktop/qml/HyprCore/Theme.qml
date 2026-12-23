pragma Singleton
import QtQuick

// Colours (Material 3 roles, computed by theme.py), typeface and shapes of the app.
QtObject {
    id: t

    property string source: "HyprLink colours"

    // Names follow Material; "on…" would read as a signal handler in QML, hence text….
    property color surface: "#131318"
    property color containerLowest: "#0e0e13"
    property color containerLow: "#1b1b21"
    property color container: "#1f1f25"
    property color containerHigh: "#2a292f"
    property color containerHighest: "#35343a"
    property color text: "#e4e1e9"
    property color textDim: "#c7c5d0"
    property color outline: "#918f9a"
    property color outlineVariant: "#46464f"
    property color primary: "#c2c1ff"
    property color textOnPrimary: "#2a2a60"
    property color primaryContainer: "#414178"
    property color textOnPrimaryContainer: "#e1dfff"
    property color secondary: "#c5c4dd"
    property color secondaryContainer: "#45455a"
    property color textOnSecondaryContainer: "#e1e0f9"
    property color tertiary: "#e8b9d0"
    property color tertiaryContainer: "#5f3c4e"
    property color textOnTertiaryContainer: "#ffd8e8"
    property color error: "#ffb4ab"
    property color errorContainer: "#93000a"
    property color textOnErrorContainer: "#ffdad6"

    readonly property var roles: ({
        surface: "surface", surfaceContainerLowest: "containerLowest", surfaceContainerLow: "containerLow",
        surfaceContainer: "container", surfaceContainerHigh: "containerHigh", surfaceContainerHighest: "containerHighest",
        onSurface: "text", onSurfaceVariant: "textDim", outline: "outline", outlineVariant: "outlineVariant",
        primary: "primary", onPrimary: "textOnPrimary", primaryContainer: "primaryContainer", onPrimaryContainer: "textOnPrimaryContainer",
        secondary: "secondary", tertiary: "tertiary", secondaryContainer: "secondaryContainer", onSecondaryContainer: "textOnSecondaryContainer",
        tertiaryContainer: "tertiaryContainer", onTertiaryContainer: "textOnTertiaryContainer",
        error: "error", errorContainer: "errorContainer", onErrorContainer: "textOnErrorContainer"
    })

    readonly property string fontSans: textFont.name
    readonly property string fontIcons: iconFont.name
    readonly property string fontMono: Qt.fontFamilies().indexOf("JetBrainsMono Nerd Font") >= 0 ? "JetBrainsMono Nerd Font" : "monospace"
    readonly property int fontSize: 15
    readonly property int fontSmall: 13

    readonly property int radiusOuter: 30   // cards, dialogs
    readonly property int radiusGroup: 26   // first and last row of a group
    readonly property int radiusInner: 6    // where two rows of a group meet

    readonly property FontLoader textFont: FontLoader { source: Qt.resolvedUrl("../../assets/fonts/GoogleSansFlex.ttf") }
    readonly property FontLoader iconFont: FontLoader { source: Qt.resolvedUrl("../../assets/fonts/HyprLinkIcons.otf") }

    // Axes of Google Sans Flex. Titles are rounder (ROND) than running text.
    function axes(size, weight, round) {
        return { "wght": weight, "ROND": round, "opsz": Math.max(12, Math.min(36, size)) };
    }

    function alpha(c, a) {
        return Qt.rgba(c.r, c.g, c.b, a);
    }

    function apply(palette) {
        if (!palette) return;
        for (const role in roles) {
            if (palette[role]) t[roles[role]] = palette[role];
        }
        if (palette.source) t.source = String(palette.source);
    }
}
