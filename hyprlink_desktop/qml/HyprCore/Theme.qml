pragma Singleton
import QtQuick

QtObject {
    id: t

    property string mode: "dark"
    property bool isDark: true
    property string source: "Graphite Default"

    property color bgBase: "#101216"
    property color bgSurface: "#191d24"
    property color bgElevated: "#222731"
    property color bgHover: "#2b3240"
    property color bgActive: "#343c4d"
    property color borderSubtle: "#2b3240"
    property color borderFocus: "#414b5f"
    property color textPrimary: "#f2f4f8"
    property color textSecondary: "#c4cad6"
    property color textMuted: "#858e9e"
    property color accent: "#7aa2f7"
    property color accentSoft: "#233252"
    property color accentCyan: "#7dcfff"
    property color success: "#73daca"
    property color warning: "#e0af68"
    property color danger: "#f7768e"

    property string fontSans: "Adwaita Sans"
    property string fontMono: "JetBrainsMono Nerd Font"

    readonly property int radiusSm: 8
    readonly property int radiusMd: 12
    readonly property int radiusLg: 16

    function alpha(c, a) {
        return Qt.rgba(c.r, c.g, c.b, a);
    }

    function apply(pal) {
        if (!pal) return;
        const colorKeys = [
            "bgBase", "bgSurface", "bgElevated", "bgHover", "bgActive",
            "borderSubtle", "borderFocus", "textPrimary", "textSecondary", "textMuted",
            "accent", "accentSoft", "accentCyan", "success", "warning", "danger"
        ];
        for (let i = 0; i < colorKeys.length; i++) {
            const k = colorKeys[i];
            if (pal[k]) t[k] = pal[k];
        }
        if (pal.mode) t.mode = String(pal.mode);
        if (pal.source) t.source = String(pal.source);
        if (pal.isDark !== undefined) t.isDark = Boolean(pal.isDark);
        if (pal.fontSans) t.fontSans = String(pal.fontSans);
        if (pal.fontMono) t.fontMono = String(pal.fontMono);
    }
}
