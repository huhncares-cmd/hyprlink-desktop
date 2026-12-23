import QtQuick
import HyprCore
import "Icons.js" as Icons

// Rounded Material icon by name, e.g. "lock" (all names: Icons.js).
Text {
    property string icon: ""
    property int size: 20

    text: Icons.glyph(icon)
    color: Theme.textDim
    font.family: Theme.fontIcons
    font.pixelSize: size
    horizontalAlignment: Text.AlignHCenter
    verticalAlignment: Text.AlignVCenter
}
