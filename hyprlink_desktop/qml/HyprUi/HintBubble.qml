import QtQuick
import HyprCore

// Draws the current hint below the button it belongs to. Fills the window.
Item {
    id: layer
    anchors.fill: parent

    Rectangle {
        id: bubble
        readonly property point spot: Hint.target ? Hint.target.mapToItem(layer, Hint.target.width / 2, Hint.target.height + 6) : Qt.point(0, 0)
        visible: Hint.target !== null
        x: Math.max(8, Math.min(layer.width - width - 8, spot.x - width / 2))
        y: spot.y + height > layer.height - 8 && Hint.target ? spot.y - height - Hint.target.height - 12 : spot.y
        implicitWidth: Math.min(label.implicitWidth + 24, 320)
        implicitHeight: label.implicitHeight + 12
        radius: 14
        color: Theme.text

        UiText {
            id: label
            anchors.centerIn: parent
            width: Math.min(implicitWidth, 296)
            wrapMode: Text.WordWrap
            text: Hint.text
            size: 13
            color: Theme.surface
        }
    }
}
