import QtQuick
import QtQuick.Layouts
import HyprCore

Rectangle {
    id: chip
    property string text: ""
    property string icon: ""
    property bool active: false
    signal clicked()

    implicitHeight: 28
    implicitWidth: row.implicitWidth + 18
    radius: 14
    color: active ? Theme.alpha(Theme.accent, 0.2) : (ma.containsMouse ? Theme.bgHover : Theme.bgElevated)
    border.width: 1
    border.color: active ? Theme.alpha(Theme.accent, 0.65) : Theme.alpha(Theme.borderSubtle, 0.8)
    Behavior on color { ColorAnimation { duration: 110 } }

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: 5
        Text {
            visible: chip.icon !== ""
            text: chip.icon
            font.family: Theme.fontMono
            font.pixelSize: 12
            color: chip.active ? Theme.accent : Theme.textMuted
        }
        Text {
            text: chip.text
            font.family: Theme.fontSans
            font.pixelSize: 12
            font.weight: chip.active ? Font.DemiBold : Font.Normal
            color: chip.active ? Theme.textPrimary : Theme.textSecondary
        }
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: chip.clicked()
    }
}
