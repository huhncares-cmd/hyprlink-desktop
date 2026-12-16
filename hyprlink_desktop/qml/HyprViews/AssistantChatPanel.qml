import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

ColumnLayout {
    id: chatPanel
    spacing: 0

    ListView {
        id: msgList
        Layout.fillWidth: true
        Layout.fillHeight: true
        topMargin: 14
        bottomMargin: 14
        leftMargin: 16
        rightMargin: 16
        spacing: 12
        clip: true
        model: Api.aiHistory

        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Connections {
            target: Api
            function onAiHistoryUpdated() {
                Qt.callLater(function() { msgList.positionViewAtEnd(); });
            }
        }

        ColumnLayout {
            anchors.centerIn: parent
            visible: Api.aiHistory.length === 0
            spacing: 6
            Text {
                Layout.alignment: Qt.AlignHCenter
                text: "󰚩"
                font.family: Theme.fontMono
                font.pixelSize: 28
                color: Theme.accent
            }
            Text {
                Layout.alignment: Qt.AlignHCenter
                text: "Ask anything about your desktop or code"
                font.family: Theme.fontSans
                font.pixelSize: 14
                font.weight: Font.Medium
                color: Theme.textPrimary
            }
            Text {
                Layout.alignment: Qt.AlignHCenter
                text: "Sessions & credentials sync automatically with HyprLink on Android"
                font.family: Theme.fontSans
                font.pixelSize: 12
                color: Theme.textMuted
            }
        }

        delegate: Item {
            id: msgWrap
            required property var modelData
            readonly property bool isUser: modelData.role === "user"
            readonly property var blocks: isUser ? [] : Markdown.parse(modelData.text || "", Theme)
            readonly property bool hasMeta: !isUser && (Boolean(modelData.thinking) || (modelData.steps && modelData.steps.length > 0))
            property bool showMeta: false

            width: ListView.view ? (ListView.view.width - 32) : 500
            implicitHeight: isUser ? userBubble.implicitHeight : assistantCol.implicitHeight

            Rectangle {
                id: userBubble
                visible: msgWrap.isUser
                anchors.right: parent.right
                width: Math.min(parent.width * 0.78, Math.max(80, uText.implicitWidth + 24))
                implicitHeight: uText.implicitHeight + 18
                radius: Theme.radiusMd
                color: Theme.accentSoft
                border.width: 1
                border.color: Theme.alpha(Theme.accent, 0.35)

                TextEdit {
                    id: uText
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 12; rightMargin: 12 }
                    text: msgWrap.modelData.text || ""
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    font.family: Theme.fontSans
                    font.pixelSize: 13
                    color: Theme.textPrimary
                    selectionColor: Theme.alpha(Theme.accent, 0.4)
                }
            }

            ColumnLayout {
                id: assistantCol
                visible: !msgWrap.isUser
                anchors { left: parent.left; right: parent.right }
                spacing: 6

                Rectangle {
                    visible: msgWrap.hasMeta
                    Layout.fillWidth: true
                    implicitHeight: metaCol.implicitHeight + 12
                    radius: Theme.radiusSm
                    color: Theme.bgSurface
                    border.width: 1
                    border.color: Theme.alpha(Theme.borderSubtle, 0.75)

                    ColumnLayout {
                        id: metaCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 6 }
                        spacing: 6

                        Item {
                            Layout.fillWidth: true
                            implicitHeight: 20

                            RowLayout {
                                anchors.fill: parent
                                spacing: 6
                                Text {
                                    text: msgWrap.showMeta ? "󰅀" : "󰅂"
                                    font.family: Theme.fontMono; font.pixelSize: 12; color: Theme.textMuted
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: ((msgWrap.modelData.steps && msgWrap.modelData.steps.length) ? (msgWrap.modelData.steps.length + " steps") : "Reasoning")
                                    font.family: Theme.fontSans; font.pixelSize: 11; font.weight: Font.Medium; color: Theme.textMuted
                                }
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: msgWrap.showMeta = !msgWrap.showMeta
                            }
                        }

                        Text {
                            visible: msgWrap.showMeta && Boolean(msgWrap.modelData.thinking)
                            Layout.fillWidth: true
                            text: msgWrap.modelData.thinking || ""
                            textFormat: Text.PlainText
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }

                        Repeater {
                            model: msgWrap.showMeta ? (msgWrap.modelData.steps || []) : []
                            delegate: Text {
                                required property var modelData
                                Layout.fillWidth: true
                                text: "• " + (modelData.title || "") + (modelData.detail ? " — " + modelData.detail : "")
                                textFormat: Text.PlainText
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                color: Theme.textMuted
                                wrapMode: Text.WordWrap
                            }
                        }
                    }
                }

                Repeater {
                    model: msgWrap.blocks
                    delegate: Item {
                        id: blk
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: blk.modelData.type === "code" ? codeBox.implicitHeight
                            : blk.modelData.type === "quote" ? quoteBox.implicitHeight
                            : blk.modelData.type === "divider" ? 10
                            : richTxt.implicitHeight

                        TextEdit {
                            id: richTxt
                            visible: blk.modelData.type === "rich" || blk.modelData.type === "table"
                            width: parent.width
                            readOnly: true
                            selectByMouse: true
                            textFormat: TextEdit.RichText
                            wrapMode: TextEdit.Wrap
                            text: blk.modelData.type === "rich"
                                ? (blk.modelData.html || "")
                                : ("<pre style='font-family:" + Theme.fontMono + "; font-size:12px;'>" + Markdown.escapeHtml(blk.modelData.raw || "") + "</pre>")
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            color: Theme.textPrimary
                            selectionColor: Theme.alpha(Theme.accent, 0.35)
                            onLinkActivated: (link) => {
                                if (/^(https?:|mailto:)/i.test(String(link || ""))) Qt.openUrlExternally(link);
                            }
                        }

                        Rectangle {
                            id: quoteBox
                            visible: blk.modelData.type === "quote"
                            width: parent.width
                            implicitHeight: qTxt.implicitHeight + 12
                            radius: 6
                            color: Theme.bgSurface
                            Rectangle { width: 3; anchors { left: parent.left; top: parent.top; bottom: parent.bottom } color: Theme.accent; radius: 2 }
                            Text {
                                id: qTxt
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 12; rightMargin: 8 }
                                text: blk.modelData.html || ""
                                textFormat: Text.RichText
                                font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary
                                wrapMode: Text.WordWrap
                            }
                        }

                        Rectangle {
                            id: codeBox
                            visible: blk.modelData.type === "code"
                            width: parent.width
                            implicitHeight: codeCol.implicitHeight + 16
                            radius: Theme.radiusSm
                            color: Theme.bgSurface
                            border.width: 1
                            border.color: Theme.borderSubtle

                            ColumnLayout {
                                id: codeCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: blk.modelData.lang || "code"
                                        textFormat: Text.PlainText
                                        font.family: Theme.fontMono; font.pixelSize: 10; color: Theme.textMuted
                                    }
                                    StudioIconBtn {
                                        icon: "󰆏"
                                        size: 22; iconSize: 11
                                        tooltip: "Copy code"
                                        onClicked: Api.runAction("copy_text", { text: blk.modelData.code || "" })
                                    }
                                }
                                TextEdit {
                                    Layout.fillWidth: true
                                    readOnly: true
                                    selectByMouse: true
                                    textFormat: TextEdit.RichText
                                    wrapMode: TextEdit.WrapAnywhere
                                    text: blk.modelData.html || ""
                                    font.family: Theme.fontMono
                                    font.pixelSize: 12
                                    color: Theme.textPrimary
                                    selectionColor: Theme.alpha(Theme.accent, 0.35)
                                }
                            }
                        }

                        Rectangle {
                            visible: blk.modelData.type === "divider"
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width
                            height: 1
                            color: Theme.borderSubtle
                        }
                    }
                }
            }
        }
    }

    Rectangle {
        visible: Api.aiBusy
        Layout.fillWidth: true
        implicitHeight: 28
        color: Theme.alpha(Theme.accent, 0.1)
        RowLayout {
            anchors { fill: parent; leftMargin: 16; rightMargin: 16 }
            spacing: 8
            Text { text: "󰔟"; font.family: Theme.fontMono; font.pixelSize: 12; color: Theme.accent }
            Text {
                Layout.fillWidth: true
                text: Api.liveStatus || "Thinking…"
                textFormat: Text.PlainText
                font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.accent
                elide: Text.ElideRight
            }
        }
    }

    // Inline Command Confirmation Gate (mandatory before any AI shell execution)
    Rectangle {
        visible: Api.pendingConfirmation !== null && Api.pendingConfirmation !== undefined
        Layout.fillWidth: true
        Layout.leftMargin: 14
        Layout.rightMargin: 14
        Layout.bottomMargin: 8
        implicitHeight: confirmCol.implicitHeight + 20
        radius: Theme.radiusSm
        color: Theme.alpha(Theme.warning, 0.12)
        border.width: 1
        border.color: Theme.alpha(Theme.warning, 0.55)

        ColumnLayout {
            id: confirmCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text { text: "󰆍"; font.family: Theme.fontMono; font.pixelSize: 14; color: Theme.warning }
                Text {
                    Layout.fillWidth: true
                    text: "Confirm Shell Command · " + ((Api.pendingConfirmation && Api.pendingConfirmation.description) ? Api.pendingConfirmation.description : "")
                    textFormat: Text.PlainText
                    font.family: Theme.fontSans; font.pixelSize: 12; font.weight: Font.DemiBold; color: Theme.textPrimary
                    elide: Text.ElideRight
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: cmdText.implicitHeight + 12
                radius: 6
                color: Theme.bgBase
                border.width: 1
                border.color: Theme.borderSubtle
                Text {
                    id: cmdText
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 8 }
                    text: "$ " + ((Api.pendingConfirmation && Api.pendingConfirmation.command) ? Api.pendingConfirmation.command : "")
                    textFormat: Text.PlainText
                    font.family: Theme.fontMono; font.pixelSize: 11; color: Theme.textPrimary
                    wrapMode: Text.WrapAnywhere
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Item { Layout.fillWidth: true }
                StudioButton {
                    text: "Reject"
                    icon: "󰅖"
                    danger: true
                    compact: true
                    onClicked: {
                        if (Api.pendingConfirmation) Api.confirmAiCommand(Api.pendingConfirmation.id, Api.pendingConfirmation.sha256, false);
                    }
                }
                StudioButton {
                    text: "Run Command"
                    icon: "󰄬"
                    primary: true
                    compact: true
                    onClicked: {
                        if (Api.pendingConfirmation) Api.confirmAiCommand(Api.pendingConfirmation.id, Api.pendingConfirmation.sha256, true);
                    }
                }
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: compCol.implicitHeight + 20
        color: Theme.bgSurface

        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top }
            height: 1
            color: Theme.alpha(Theme.borderSubtle, 0.8)
        }

        ColumnLayout {
            id: compCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10; leftMargin: 14; rightMargin: 14 }
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                StudioChip {
                    icon: "󰍹"
                    text: "Context"
                    active: Boolean(Api.aiConfig.screen_context)
                    onClicked: Api.saveAiConfig({ screen_context: !Api.aiConfig.screen_context }, "")
                }
                StudioChip {
                    icon: "󰄄"
                    text: "Screen"
                    active: Boolean(Api.aiConfig.attach_screenshot)
                    onClicked: Api.saveAiConfig({ attach_screenshot: !Api.aiConfig.attach_screenshot }, "")
                }
                StudioChip {
                    icon: "󰆍"
                    text: "Shell"
                    active: Boolean(Api.aiConfig.system_actions)
                    onClicked: Api.saveAiConfig({ system_actions: !Api.aiConfig.system_actions }, "")
                }
                StudioChip {
                    icon: "󰍛"
                    text: "Memory"
                    active: Boolean(Api.aiConfig.memory_writes)
                    onClicked: Api.saveAiConfig({ memory_writes: !Api.aiConfig.memory_writes }, "")
                }
                Item { Layout.fillWidth: true }
                StudioIconBtn {
                    visible: Api.aiHistory.length > 0
                    icon: "󰎟"
                    size: 26; iconSize: 12; danger: true
                    tooltip: "Clear current chat"
                    onClicked: Api.aiSessionAction("clear", "", "")
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: Math.min(110, Math.max(38, chatInput.implicitHeight + 14))
                    radius: Theme.radiusSm
                    color: Theme.bgBase
                    border.width: 1
                    border.color: chatInput.activeFocus ? Theme.accent : Theme.borderSubtle

                    Flickable {
                        anchors { fill: parent; leftMargin: 10; rightMargin: 10; topMargin: 7; bottomMargin: 7 }
                        contentWidth: width
                        contentHeight: chatInput.implicitHeight
                        clip: true

                        TextArea {
                            id: chatInput
                            width: parent.width
                            color: Theme.textPrimary
                            placeholderText: "Message HyprLink Assistant… (Enter to send)"
                            placeholderTextColor: Theme.textMuted
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            wrapMode: TextArea.Wrap
                            background: Item {}
                            Keys.onReturnPressed: (event) => {
                                if (event.modifiers & Qt.ShiftModifier) {
                                    event.accepted = false;
                                } else {
                                    event.accepted = true;
                                    const t = chatInput.text.trim();
                                    if (t && !Api.aiBusy) {
                                        chatInput.text = "";
                                        Api.sendAiMessage(t);
                                    }
                                }
                            }
                        }
                    }
                }

                StudioButton {
                    icon: Api.aiBusy ? "󰔟" : "󰒊"
                    text: "Send"
                    primary: true
                    enabled: !Api.aiBusy && chatInput.text.trim().length > 0
                    onClicked: {
                        const t = chatInput.text.trim();
                        if (t) {
                            chatInput.text = "";
                            Api.sendAiMessage(t);
                        }
                    }
                }
            }
        }
    }
}
