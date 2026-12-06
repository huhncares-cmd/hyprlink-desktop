import QtQuick
import HyprCore

Rectangle {
    id: sw
    property bool checked: false
    signal toggled(bool value)

    implicitWidth: 42
    implicitHeight: 24
    radius: 12
    color: checked ? Theme.accent : Theme.bgActive
    Behavior on color { ColorAnimation { duration: 140 } }

    Rectangle {
        width: 18
        height: 18
        radius: 9
        anchors.verticalCenter: parent.verticalCenter
        x: sw.checked ? parent.width - width - 3 : 3
        color: sw.checked ? Theme.bgBase : Theme.textPrimary
        Behavior on x { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
    }

    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: sw.toggled(!sw.checked)
    }
}
