import QtQuick
import QtQuick.Layouts
import HyprCore

// Heading above a group.
RowLayout {
    id: header
    property string title: ""
    default property alias trailing: trailingRow.data
    Layout.fillWidth: true
    Layout.leftMargin: 8
    Layout.rightMargin: 4
    Layout.topMargin: 10
    Layout.bottomMargin: 2
    Layout.minimumHeight: 34
    spacing: 8

    UiText { Layout.fillWidth: true; text: header.title; title: true; size: 18 }
    RowLayout { id: trailingRow; spacing: 4 }
}
