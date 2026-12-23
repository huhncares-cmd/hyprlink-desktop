import QtQuick
import QtQuick.Layouts
import HyprCore

// Something the user should decide on. `urgent` for problems. Buttons are the default property.
Rectangle {
    id: banner
    property string icon: ""
    property string title: ""
    property string text: ""
    property bool urgent: false
    readonly property color ink: urgent ? Theme.textOnErrorContainer : Theme.textOnSecondaryContainer
    default property alias buttons: buttonRow.data

    Layout.fillWidth: true
    implicitHeight: row.implicitHeight + 32
    radius: Theme.radiusGroup
    color: urgent ? Theme.errorContainer : Theme.secondaryContainer

    RowLayout {
        id: row
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 20; rightMargin: 16 }
        spacing: 16

        Icon { icon: banner.icon; size: 26; color: banner.ink }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            UiText { Layout.fillWidth: true; text: banner.title; strong: true; size: 16; color: banner.ink; wrapMode: Text.WordWrap }
            UiText { Layout.fillWidth: true; visible: text !== ""; text: banner.text; size: 14; color: banner.ink; wrapMode: Text.WordWrap }
        }
        RowLayout { id: buttonRow; spacing: 8 }
    }
}
