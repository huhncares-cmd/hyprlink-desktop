import QtQuick
import QtQuick.Layouts
import HyprCore

// One surface inside a Group: large corners at the ends of the group, small ones in between.
Rectangle {
    id: row
    property bool first: y < 1
    property bool last: parent ? y + height > parent.height - 1 : true
    property color base: Theme.container
    property real outer: Theme.radiusGroup

    Layout.fillWidth: true
    color: base
    topLeftRadius: first ? outer : Theme.radiusInner
    topRightRadius: first ? outer : Theme.radiusInner
    bottomLeftRadius: last ? outer : Theme.radiusInner
    bottomRightRadius: last ? outer : Theme.radiusInner
}
