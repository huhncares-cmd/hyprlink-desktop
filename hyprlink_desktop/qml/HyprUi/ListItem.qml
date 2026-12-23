import QtQuick
import QtQuick.Layouts
import HyprCore

// Row of a Group: optional icon, title and explanation, controls on the right (default property).
GroupRow {
    id: item
    property string icon: ""
    property color iconColor: Theme.textDim
    property string title: ""
    property string subtitle: ""
    property int titleSize: Theme.fontSize
    property int subtitleLines: 1
    property bool monoSubtitle: false
    property bool selected: false
    property bool interactive: false
    default property alias trailing: trailingRow.data
    property alias leading: leadingRow.data
    readonly property bool hovered: hover.hovered
    readonly property color ink: selected ? Theme.textOnPrimary : Theme.text
    readonly property color shade: Qt.tint(color, Theme.alpha(ink, interactive && hovered ? 0.06 : 0))
    signal clicked()

    implicitHeight: Math.max(subtitle !== "" ? 64 : 56, texts.implicitHeight + 24, trailingRow.implicitHeight + 16)
    color: selected ? Theme.primary : base
    Behavior on color { ColorAnimation { duration: 120 } }

    HoverHandler { id: hover }

    Rectangle {
        anchors.fill: parent
        topLeftRadius: item.topLeftRadius
        topRightRadius: item.topRightRadius
        bottomLeftRadius: item.bottomLeftRadius
        bottomRightRadius: item.bottomRightRadius
        color: item.ink
        opacity: item.interactive && item.hovered ? 0.06 : 0
    }

    MouseArea {
        anchors.fill: parent
        enabled: item.interactive
        cursorShape: item.interactive ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: item.clicked()
    }

    RowLayout {
        anchors { fill: parent; leftMargin: 18; rightMargin: 14 }
        spacing: 14

        RowLayout { id: leadingRow; visible: children.length > 0; Layout.leftMargin: -4 }

        Icon {
            visible: item.icon !== ""
            icon: item.icon
            size: 23
            color: item.selected ? Theme.textOnPrimary : item.iconColor
        }

        ColumnLayout {
            id: texts
            Layout.fillWidth: true
            spacing: 1
            UiText {
                Layout.fillWidth: true
                text: item.title
                size: item.titleSize
                strong: item.selected
                color: item.ink
            }
            UiText {
                Layout.fillWidth: true
                visible: item.subtitle !== ""
                text: item.subtitle
                small: true
                mono: item.monoSubtitle
                size: item.monoSubtitle ? 12 : Theme.fontSmall
                wrapMode: item.subtitleLines > 1 ? Text.WordWrap : Text.NoWrap
                maximumLineCount: item.subtitleLines
                color: item.selected ? Theme.textOnPrimary : Theme.textDim
            }
        }

        RowLayout {
            id: trailingRow
            spacing: 8
        }
    }
}
