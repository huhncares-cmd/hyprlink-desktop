import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// The open chat, the command that waits for approval and the message field.
ColumnLayout {
    id: panel
    spacing: 10

    readonly property real side: Math.max(20, (width - 920) / 2)
    readonly property var confirmation: Api.pendingConfirmation
    function send() {
        const text = input.text.trim();
        if (!text || Api.aiBusy) return;
        input.text = "";
        Api.sendAiMessage(text);
    }
    function decide(approved) {
        if (confirmation) Api.confirmAiCommand(confirmation.id, confirmation.sha256, approved);
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        // Not a ListView: its positionViewAtEnd() can loop forever with rows that grow after creation
        Flickable {
            id: list
            property bool atEnd: true
            anchors.fill: parent
            contentWidth: width
            contentHeight: messages.implicitHeight + 16
            boundsBehavior: Flickable.StopAtBounds
            clip: true

            function toEnd() { contentY = Math.max(0, contentHeight - height); }
            onMovementEnded: atEnd = contentY >= contentHeight - height - 40
            onContentHeightChanged: if (atEnd) toEnd()
            onHeightChanged: if (atEnd) toEnd()

            Column {
                id: messages
                x: panel.side
                y: 6
                width: list.width - 2 * panel.side
                spacing: 12
                Repeater {
                    model: Api.aiHistory.length
                    delegate: MessageView {
                        required property int index
                        width: messages.width
                        message: Api.aiHistory[index] || ({})
                        onCopyRequested: (text) => Api.runAction("copy_text", { text: text })
                    }
                }
            }
            // Another chat or a new question starts at the end again
            Connections {
                target: Api
                function onAiSessionChanged() { list.atEnd = true; list.toEnd(); }
                function onAiBusyChanged() { if (Api.aiBusy) { list.atEnd = true; list.toEnd(); } }
            }
        }
        ScrollHandle { view: list }

        ColumnLayout {
            anchors.centerIn: parent
            width: Math.min(360, parent.width - 40)
            visible: Api.aiHistory.length === 0
            spacing: 6
            UiText { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: I18n.tr("How can I help?"); title: true; size: 24 }
            UiText {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                muted: true
                text: I18n.tr("Ask about this PC, your files or your code. Your chats are also available on your phone.")
            }
        }
    }

    // The phone or another window may show the reply; here at least the current step is visible
    RowLayout {
        visible: Api.aiBusy
        Layout.leftMargin: panel.side + 8
        Layout.rightMargin: panel.side + 8
        spacing: 8
        Icon {
            icon: "sync"
            size: 19
            RotationAnimation on rotation { running: Api.aiBusy; loops: Animation.Infinite; from: 360; to: 0; duration: 1400 }
        }
        UiText { Layout.fillWidth: true; text: Api.liveStatus || I18n.tr("Thinking…"); muted: true; size: 14 }
    }

    // ---- command approval: nothing runs without it -----------------------------------
    Group {
        visible: panel.confirmation !== null
        Layout.leftMargin: panel.side
        Layout.rightMargin: panel.side
        GroupBox {
            base: Theme.containerHigh
            UiText { Layout.fillWidth: true; text: (panel.confirmation && panel.confirmation.description) || I18n.tr("The assistant wants to run a command"); strong: true; wrapMode: Text.WordWrap }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: command.implicitHeight + 24
                radius: 14
                color: Theme.containerLowest
                UiText {
                    id: command
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                    text: (panel.confirmation && panel.confirmation.command) || ""
                    mono: true
                    size: 13
                    wrapMode: Text.WrapAnywhere
                    elide: Text.ElideNone
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 3
            component Choice: Rectangle {
                id: choice
                property string label: ""
                property bool primary: false
                signal clicked()
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                implicitHeight: 52
                radius: Theme.radiusInner
                bottomLeftRadius: primary ? Theme.radiusInner : 26
                bottomRightRadius: primary ? 26 : Theme.radiusInner
                color: primary ? Theme.primary : choiceArea.containsMouse ? Theme.containerHighest : Theme.containerHigh
                UiText { anchors.centerIn: parent; text: choice.label; strong: true; color: choice.primary ? Theme.textOnPrimary : Theme.text }
                MouseArea { id: choiceArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: choice.clicked() }
            }
            Choice { label: I18n.tr("Deny"); onClicked: panel.decide(false) }
            Choice { label: I18n.tr("Run"); primary: true; onClicked: panel.decide(true) }
        }
    }

    // ---- what the assistant may do, and the message ------------------------------------
    AssistantRights {
        Layout.fillWidth: true
        Layout.leftMargin: panel.side
        Layout.rightMargin: panel.side
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: panel.side
        Layout.rightMargin: panel.side
        Layout.bottomMargin: 20
        spacing: 8
        TextBox { id: input; Layout.fillWidth: true; submits: true; placeholder: I18n.tr("Message"); onSubmitted: panel.send() }
        IconButton {
            Layout.alignment: Qt.AlignBottom
            icon: Api.aiBusy ? "hourglass_empty" : "send"
            size: 52
            iconSize: 24
            active: true
            enabled: !Api.aiBusy && input.text.trim().length > 0
            onClicked: panel.send()
        }
    }
}
