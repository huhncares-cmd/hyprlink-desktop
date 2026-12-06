import QtQuick
import HyprCore

Rectangle {
    id: btn
    property string icon: ""
    property int size: 30
    property int iconSize: 14
    property bool active: false
    property bool danger: false
    property string tooltip: ""
    signal clicked()

    implicitWidth: size
    implicitHeight: size
    radius: Theme.radiusSm
    opacity: enabled ? 1.0 : 0.4
    color: active
        ? Theme.alpha(Theme.accent, 0.2)
        : (ma.containsMouse ? (danger ? Theme.alpha(Theme.danger, 0.16) : Theme.bgHover) : "transparent")
    border.width: active ? 1 : 0
    border.color: Theme.alpha(Theme.accent, 0.5)
    Behavior on color { ColorAnimation { duration: 110 } }

    Text {
        anchors.centerIn: parent
        text: btn.icon
        font.family: Theme.fontMono
        font.pixelSize: btn.iconSize
        color: btn.active
            ? Theme.accent
            : (btn.danger && ma.containsMouse ? Theme.danger : (ma.containsMouse ? Theme.textPrimary : Theme.textSecondary))
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: btn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: if (btn.enabled) btn.clicked()
    }
}
