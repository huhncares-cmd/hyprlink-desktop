import QtQuick
import HyprCore

// Slim scroll bar at the right edge of a Flickable (declare it next to the view, not inside).
Rectangle {
    id: handle
    required property Flickable view
    readonly property real room: view.height - 16

    visible: view.visible && view.visibleArea.heightRatio < 0.999
    parent: view.parent
    x: view.x + view.width - width - 4
    y: view.y + 8 + view.visibleArea.yPosition * room
    width: ma.containsMouse || ma.pressed ? 8 : 5
    height: Math.max(36, view.visibleArea.heightRatio * room)
    radius: width / 2
    color: Theme.outline
    opacity: ma.containsMouse || ma.pressed ? 0.9 : view.moving ? 0.6 : 0.3
    Behavior on opacity { NumberAnimation { duration: 160 } }
    Behavior on width { NumberAnimation { duration: 120 } }

    MouseArea {
        id: ma
        property real grab: 0
        anchors { fill: parent; margins: -5 }
        hoverEnabled: true
        preventStealing: true
        onPressed: (m) => grab = m.y
        onPositionChanged: (m) => {
            if (!pressed) return;
            const top = handle.y - handle.view.y - 8 + m.y - grab;
            const span = handle.room - handle.height;
            handle.view.contentY = Math.max(0, Math.min(1, top / Math.max(1, span))) * (handle.view.contentHeight - handle.view.height);
        }
    }
}
