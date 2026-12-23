import QtQuick
import QtQuick.Layouts
import HyprCore

// GroupRow for free content instead of a list row.
GroupRow {
    id: box
    default property alias content: column.data
    property alias spacing: column.spacing
    property int padding: 18

    implicitHeight: column.implicitHeight + padding * 2

    ColumnLayout {
        id: column
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: box.padding }
        spacing: 10
    }
}
