import QtQuick
import QtQuick.Layouts
import HyprCore

// Choice in a loose row: filled when on.
Rectangle {
    id: chip
    property string icon: ""
    property string label: ""
    property bool on: false
    readonly property color ink: on ? Theme.textOnPrimary : Theme.text
    signal toggled()

    implicitHeight: 38
    implicitWidth: Math.min(row.implicitWidth + 30, 420)
    radius: height / 2
    color: on ? Theme.primary : Theme.containerHigh
    Behavior on color { ColorAnimation { duration: 120 } }

    Rectangle { anchors.fill: parent; radius: parent.radius; color: chip.ink; opacity: ma.containsMouse ? 0.08 : 0 }
    RowLayout {
        id: row
        anchors.centerIn: parent
        width: Math.min(implicitWidth, chip.width - 24)
        spacing: 6
        Icon { visible: chip.icon !== ""; icon: chip.icon; size: 18; color: chip.ink }
        UiText { Layout.fillWidth: true; text: chip.label; size: 14; strong: chip.on; color: chip.ink }
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: chip.toggled()
    }
}
