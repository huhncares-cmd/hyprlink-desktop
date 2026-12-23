import QtQuick
import QtQuick.Layouts
import HyprCore

// Pill button. `primary` for the main action, `danger` for destructive ones, otherwise tonal.
Rectangle {
    id: btn
    property string text: ""
    property string icon: ""
    property bool primary: false
    property bool danger: false
    property bool busy: false
    property color base: Theme.secondaryContainer
    property color ink: Theme.textOnSecondaryContainer
    readonly property color fg: primary ? Theme.textOnPrimary : danger ? Theme.textOnErrorContainer : ink
    signal clicked()

    implicitHeight: 40
    implicitWidth: row.implicitWidth + 36
    radius: ma.pressed ? 12 : height / 2
    color: primary ? Theme.primary : danger ? Theme.errorContainer : base
    opacity: enabled ? 1 : 0.45
    Behavior on radius { NumberAnimation { duration: 120 } }

    Rectangle { anchors.fill: parent; radius: parent.radius; color: btn.fg; opacity: ma.containsMouse && btn.enabled ? 0.1 : 0 }

    RowLayout {
        id: row
        anchors.centerIn: parent
        width: Math.min(implicitWidth, btn.width - 16)
        spacing: 7
        Icon {
            visible: btn.icon !== "" || btn.busy
            icon: btn.busy ? "hourglass_empty" : btn.icon
            size: 19
            color: btn.fg
        }
        UiText {
            Layout.fillWidth: true
            visible: text !== ""
            text: btn.text
            strong: true
            size: 14
            color: btn.fg
        }
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        enabled: btn.enabled && !btn.busy
        onClicked: btn.clicked()
    }
}
