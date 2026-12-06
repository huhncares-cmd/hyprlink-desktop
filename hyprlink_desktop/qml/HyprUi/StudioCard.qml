import QtQuick
import HyprCore

Rectangle {
    id: card
    property bool elevated: false
    property bool accentBorder: false

    radius: Theme.radiusMd
    color: elevated ? Theme.bgElevated : Theme.bgSurface
    border.width: 1
    border.color: accentBorder ? Theme.alpha(Theme.accent, 0.55) : Theme.alpha(Theme.borderSubtle, 0.85)
}
