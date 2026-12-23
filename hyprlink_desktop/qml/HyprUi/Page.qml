import QtQuick
import QtQuick.Layouts
import HyprCore

// Scrolling page with the big title that says where you are. `actions` go to the right of it.
Item {
    id: page
    property string title: ""
    property alias actions: actionRow.data
    property alias scroller: flick
    default property alias content: column.data

    Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight + 24 + 28
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        ColumnLayout {
            id: column
            // Very wide windows keep a readable width
            width: Math.min(flick.width - 52, 1080)
            x: (flick.width - width) / 2
            y: 24
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Layout.minimumHeight: 40
                Layout.bottomMargin: 8
                spacing: 8
                UiText { Layout.fillWidth: true; text: page.title; title: true; size: 30 }
                RowLayout { id: actionRow; spacing: 6 }
            }
        }
    }
    ScrollHandle { view: flick }
}
