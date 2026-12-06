import QtQuick
import QtQuick.Layouts
import HyprCore

Rectangle {
    id: btn
    property string text: ""
    property string icon: ""
    property bool primary: false
    property bool danger: false
    property bool subtle: false
    property bool compact: false
    signal clicked()

    implicitHeight: compact ? 30 : 34
    implicitWidth: row.implicitWidth + (compact ? 20 : 26)
    radius: Theme.radiusSm
    opacity: enabled ? 1.0 : 0.45

    color: {
        if (primary) return ma.pressed ? Theme.alpha(Theme.accent, 0.8) : (ma.containsMouse ? Theme.alpha(Theme.accent, 0.9) : Theme.accent);
        if (danger) return ma.containsMouse ? Theme.alpha(Theme.danger, 0.24) : Theme.alpha(Theme.danger, 0.14);
        if (subtle) return ma.containsMouse ? Theme.bgHover : "transparent";
        return ma.containsMouse ? Theme.bgHover : Theme.bgElevated;
    }
    border.width: primary ? 0 : 1
    border.color: {
        if (danger) return Theme.alpha(Theme.danger, 0.45);
        if (subtle) return ma.containsMouse ? Theme.borderSubtle : "transparent";
        return ma.containsMouse ? Theme.borderFocus : Theme.borderSubtle;
    }
    Behavior on color { ColorAnimation { duration: 110 } }

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: 7

        Text {
            visible: btn.icon !== ""
            text: btn.icon
            font.family: Theme.fontMono
            font.pixelSize: btn.compact ? 13 : 14
            color: btn.primary ? Theme.bgBase : (btn.danger ? Theme.danger : Theme.accent)
        }
        Text {
            visible: btn.text !== ""
            text: btn.text
            font.family: Theme.fontSans
            font.pixelSize: btn.compact ? 12 : 13
            font.weight: btn.primary ? Font.DemiBold : Font.Medium
            color: btn.primary ? Theme.bgBase : (btn.danger ? Theme.danger : Theme.textPrimary)
        }
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: btn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: if (btn.enabled) btn.clicked()
    }
}
