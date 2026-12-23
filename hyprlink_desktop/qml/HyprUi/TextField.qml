import QtQuick
import HyprCore

// Single-line input with placeholder.
Rectangle {
    id: field
    property alias text: input.text
    property alias input: input
    property string placeholder: ""
    property bool password: false
    property string icon: ""
    property bool mono: false
    signal accepted()
    signal edited(string text)
    signal cancelled()          // Escape
    signal focusLost()

    implicitHeight: 46
    implicitWidth: 160
    radius: height / 2
    color: Theme.containerHigh
    border.width: input.activeFocus ? 2 : 0
    border.color: Theme.primary

    function focusInput() {
        input.forceActiveFocus();
    }

    Icon { visible: field.icon !== ""; anchors { left: parent.left; leftMargin: 18; verticalCenter: parent.verticalCenter } icon: field.icon; size: 21 }

    TextInput {
        id: input
        anchors { fill: parent; leftMargin: field.icon !== "" ? 50 : 20; rightMargin: 18 }
        verticalAlignment: TextInput.AlignVCenter
        color: Theme.text
        selectionColor: Theme.alpha(Theme.primary, 0.4)
        font.family: field.mono ? Theme.fontMono : Theme.fontSans
        font.pixelSize: field.mono ? 14 : Theme.fontSize
        font.variableAxes: field.mono ? ({}) : Theme.axes(Theme.fontSize, 450, 0)
        echoMode: field.password ? TextInput.Password : TextInput.Normal
        selectByMouse: true
        clip: true
        onAccepted: field.accepted()
        onTextEdited: field.edited(text)
        onActiveFocusChanged: if (!activeFocus) field.focusLost()
        Keys.onEscapePressed: field.cancelled()

        UiText {
            anchors.fill: parent
            visible: !input.text
            text: field.placeholder
            muted: true
            size: input.font.pixelSize
        }
    }
}
