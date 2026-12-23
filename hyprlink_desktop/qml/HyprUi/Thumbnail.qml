import QtQuick
import HyprCore

// Picture with rounded corners; shows an icon until (or if) there is nothing to see.
// The corners are painted over with `cover`, the colour behind it: works without a graphics card.
Item {
    id: thumb
    property alias source: image.source
    property string fallback: "image"
    property int radius: 14
    property color cover: Theme.container
    readonly property bool ready: image.status === Image.Ready

    implicitWidth: 44
    implicitHeight: 44

    Rectangle {
        anchors.fill: parent
        visible: !thumb.ready
        radius: thumb.radius
        color: Theme.secondaryContainer
        Icon { anchors.centerIn: parent; icon: thumb.fallback; size: 22; color: Theme.textOnSecondaryContainer }
    }
    Item {
        anchors.fill: parent
        clip: true
        Image {
            id: image
            anchors.fill: parent
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            sourceSize: Qt.size(thumb.width * 2, thumb.height * 2)
        }
    }
    Rectangle {
        readonly property int edge: Math.ceil(thumb.radius / 2)
        anchors { fill: parent; margins: -edge }
        visible: thumb.ready
        radius: thumb.radius + edge
        color: "transparent"
        border { width: edge; color: thumb.cover }
    }
}
