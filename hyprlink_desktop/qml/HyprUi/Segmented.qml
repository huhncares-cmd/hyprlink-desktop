import QtQuick
import QtQuick.Layouts
import HyprCore

// Connected buttons: the chosen one is filled and turns into a pill.
// `options` is a list of { value, label, icon }. With `chosen` several can be on at once.
RowLayout {
    id: seg
    property var options: []
    property var current
    property var chosen: (value) => value === seg.current
    property bool checks: false       // several choices: a check mark instead of the filled pill
    property int segmentHeight: 44
    property color base: Theme.containerHigh
    signal picked(var value)

    Layout.fillWidth: true
    spacing: 3

    Repeater {
        model: seg.options
        delegate: Rectangle {
            id: part
            required property var modelData
            required property int index
            readonly property bool on: seg.chosen(modelData.value)
            readonly property bool filled: on && !seg.checks
            readonly property color ink: filled ? Theme.textOnPrimary : Theme.text
            readonly property real pill: height / 2
            readonly property real startRadius: filled || index === 0 ? pill : 8
            readonly property real endRadius: filled || index === seg.options.length - 1 ? pill : 8

            Layout.fillWidth: true
            Layout.preferredWidth: 1
            implicitHeight: seg.segmentHeight
            topLeftRadius: startRadius
            bottomLeftRadius: startRadius
            topRightRadius: endRadius
            bottomRightRadius: endRadius
            color: filled ? Theme.primary : seg.base
            Behavior on color { ColorAnimation { duration: 140 } }
            Behavior on topLeftRadius { NumberAnimation { duration: 160 } }
            Behavior on bottomLeftRadius { NumberAnimation { duration: 160 } }
            Behavior on topRightRadius { NumberAnimation { duration: 160 } }
            Behavior on bottomRightRadius { NumberAnimation { duration: 160 } }

            Rectangle {
                anchors.fill: parent
                topLeftRadius: part.topLeftRadius; bottomLeftRadius: part.bottomLeftRadius
                topRightRadius: part.topRightRadius; bottomRightRadius: part.bottomRightRadius
                color: part.ink
                opacity: ma.containsMouse ? 0.08 : 0
            }
            RowLayout {
                id: content
                anchors.centerIn: parent
                width: Math.min(implicitWidth, part.width - 10)
                spacing: 5
                Icon {
                    visible: icon !== ""
                    icon: seg.checks && part.on ? "check" : (part.modelData.icon || "")
                    size: 18
                    color: part.ink
                }
                UiText {
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: part.modelData.label || ""
                    size: 14
                    strong: true
                    color: part.ink
                }
            }
            MouseArea {
                id: ma
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: seg.picked(part.modelData.value)
            }
        }
    }
}
