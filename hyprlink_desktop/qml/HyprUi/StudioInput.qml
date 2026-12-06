import QtQuick
import QtQuick.Controls
import HyprCore

Rectangle {
    id: box
    property alias text: input.text
    property alias placeholder: input.placeholderText
    property bool password: false
    property bool mono: false
    property alias inputFocus: input.activeFocus
    signal accepted()
    signal edited(string val)

    implicitHeight: 34
    radius: Theme.radiusSm
    color: Theme.bgBase
    border.width: 1
    border.color: input.activeFocus ? Theme.accent : Theme.borderSubtle
    Behavior on border.color { ColorAnimation { duration: 110 } }

    TextField {
        id: input
        anchors { fill: parent; leftMargin: 8; rightMargin: 8 }
        verticalAlignment: Text.AlignVCenter
        color: Theme.textPrimary
        placeholderTextColor: Theme.textMuted
        selectionColor: Theme.alpha(Theme.accent, 0.35)
        selectedTextColor: Theme.textPrimary
        font.family: box.mono ? Theme.fontMono : Theme.fontSans
        font.pixelSize: 13
        echoMode: box.password ? TextInput.Password : TextInput.Normal
        background: Item {}
        onAccepted: box.accepted()
        onTextEdited: box.edited(text)
    }
}
