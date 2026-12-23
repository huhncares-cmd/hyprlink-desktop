import QtQuick
import QtQuick.Layouts
import HyprCore

// Card in front of the whole window. Escape or a click next to it closes it.
FocusScope {
    id: dialog
    property string title: ""
    property int cardWidth: 480
    property bool shown: false
    default property alias content: column.data

    function open() { shown = true; forceActiveFocus(); }
    function close() { shown = false; }

    parent: Window.contentItem
    anchors.fill: parent
    z: 50
    visible: opacity > 0
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 140 } }
    Keys.onEscapePressed: close()

    Rectangle { anchors.fill: parent; color: "#000000"; opacity: 0.55 }
    MouseArea { anchors.fill: parent; hoverEnabled: true; onClicked: dialog.close(); onWheel: (w) => w.accepted = true }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(dialog.cardWidth, dialog.width - 48)
        height: Math.min(column.implicitHeight + 40, dialog.height - 48)
        radius: Theme.radiusOuter
        color: Theme.containerLow
        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: column
            anchors { fill: parent; margins: 20 }
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 6
                UiText { Layout.fillWidth: true; text: dialog.title; title: true; size: 22 }
                IconButton { icon: "close"; onClicked: dialog.close() }
            }
        }
    }
}
