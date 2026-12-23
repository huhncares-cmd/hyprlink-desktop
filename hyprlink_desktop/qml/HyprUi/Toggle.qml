import QtQuick
import HyprCore

// Material switch: filled with a check mark when on, an outline when off.
Rectangle {
    id: sw
    property bool checked: false
    signal toggled(bool value)

    implicitWidth: 52
    implicitHeight: 32
    radius: height / 2
    color: checked ? Theme.primary : Theme.containerHighest
    border.width: checked ? 0 : 2
    border.color: Theme.outline
    opacity: enabled ? 1 : 0.45
    Behavior on color { ColorAnimation { duration: 140 } }

    Rectangle {
        width: sw.checked ? 24 : 16
        height: width
        radius: width / 2
        anchors.verticalCenter: parent.verticalCenter
        x: sw.checked ? sw.width - width - 4 : 8
        color: sw.checked ? Theme.textOnPrimary : Theme.outline
        Behavior on x { NumberAnimation { duration: 160; easing.type: Easing.OutBack } }
        Behavior on width { NumberAnimation { duration: 140 } }
        Icon { anchors.centerIn: parent; visible: sw.checked; icon: "check"; size: 16; color: Theme.primary }
    }

    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: sw.toggled(!sw.checked)
    }
}
