import QtQuick
import HyprCore

// Round icon button: quiet until hovered, filled while `active`, or always filled with `tonal`.
Rectangle {
    id: btn
    property string icon: ""
    property int size: 40
    property int iconSize: Math.round(size * 0.56)
    property bool active: false
    property bool tonal: false
    property bool danger: false
    property color ink: Theme.textDim
    property string hint: ""          // shown after resting on the button
    readonly property bool hovered: ma.containsMouse
    readonly property color fg: active ? Theme.textOnPrimary
        : danger && hovered ? Theme.textOnErrorContainer
        : tonal ? Theme.textOnSecondaryContainer : hovered && ink === Theme.textDim ? Theme.text : ink
    signal clicked()

    implicitWidth: size
    implicitHeight: size
    radius: ma.pressed ? size * 0.32 : size / 2
    color: active ? Theme.primary
         : danger && hovered ? Theme.errorContainer
         : tonal ? Theme.secondaryContainer
         : hovered ? Theme.alpha(Theme.text, 0.1) : "transparent"
    opacity: enabled ? 1 : 0.4
    Behavior on radius { NumberAnimation { duration: 120 } }
    Behavior on color { ColorAnimation { duration: 120 } }

    Icon {
        anchors.centerIn: parent
        icon: btn.icon
        size: btn.iconSize
        color: btn.fg
    }

    Timer { interval: 500; running: btn.hovered && btn.hint !== ""; onTriggered: Hint.show(btn, btn.hint) }
    onHoveredChanged: if (!hovered) Hint.hide(btn)
    onVisibleChanged: if (!visible) Hint.hide(btn)
    Component.onDestruction: Hint.hide(btn)

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: { Hint.hide(btn); btn.clicked(); }
    }
}
