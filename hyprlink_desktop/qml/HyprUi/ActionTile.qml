import QtQuick
import QtQuick.Layouts
import HyprCore

// Round action with its name underneath, like in Android's share sheet.
ColumnLayout {
    id: tile
    property string icon: ""
    property string label: ""
    property bool danger: false
    property color base: Theme.secondaryContainer
    property color ink: Theme.textOnSecondaryContainer
    property color labelColor: Theme.textDim
    property int shapeWidth: 64
    readonly property real labelWidth: name.implicitWidth
    signal clicked()

    Layout.fillWidth: true
    Layout.preferredWidth: 1
    spacing: 5
    opacity: enabled ? 1 : 0.4

    Rectangle {
        Layout.alignment: Qt.AlignHCenter
        implicitWidth: tile.shapeWidth
        implicitHeight: 54
        radius: ma.pressed ? 16 : 27
        color: tile.danger && ma.containsMouse ? Theme.errorContainer : tile.base
        Behavior on radius { NumberAnimation { duration: 120 } }
        Behavior on color { ColorAnimation { duration: 120 } }
        Rectangle { anchors.fill: parent; radius: parent.radius; color: tile.ink; opacity: ma.containsMouse && !tile.danger ? 0.1 : 0 }
        Icon {
            anchors.centerIn: parent
            icon: tile.icon
            size: 25
            color: tile.danger && ma.containsMouse ? Theme.textOnErrorContainer : tile.ink
        }
        MouseArea {
            id: ma
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: tile.clicked()
        }
    }
    UiText {
        id: name
        Layout.fillWidth: true
        horizontalAlignment: Text.AlignHCenter
        text: tile.label
        size: 13
        color: tile.labelColor
    }
}
