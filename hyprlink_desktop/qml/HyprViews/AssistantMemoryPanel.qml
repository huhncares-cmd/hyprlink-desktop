import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Flickable {
    id: memPanel

    signal closeRequested()

    contentWidth: width
    contentHeight: memCol.implicitHeight + 36
    clip: true
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    ColumnLayout {
        id: memCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
        spacing: 12

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: addMemCol.implicitHeight + 24
            ColumnLayout {
                id: addMemCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 8
                Text {
                    text: "Add Memory Note (~/ai-memory/*.md)"
                    font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.DemiBold; color: Theme.textPrimary
                }
                StudioInput {
                    id: memTitle
                    Layout.fillWidth: true
                    placeholder: "Note title (e.g. Project paths)"
                }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 74
                    radius: Theme.radiusSm
                    color: Theme.bgBase
                    border.width: 1
                    border.color: memBody.activeFocus ? Theme.accent : Theme.borderSubtle
                    Flickable {
                        anchors { fill: parent; margins: 8 }
                        contentWidth: width
                        contentHeight: memBody.implicitHeight
                        clip: true
                        TextArea {
                            id: memBody
                            width: parent.width
                            color: Theme.textPrimary
                            placeholderText: "Markdown content…"
                            placeholderTextColor: Theme.textMuted
                            font.family: Theme.fontSans
                            font.pixelSize: 12
                            wrapMode: TextArea.Wrap
                            background: Item {}
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Item { Layout.fillWidth: true }
                    StudioButton { text: "Back"; compact: true; onClicked: memPanel.closeRequested() }
                    StudioButton {
                        text: "Save Note"
                        icon: "󰆓"
                        primary: true
                        compact: true
                        enabled: memTitle.text.trim().length > 0 && memBody.text.trim().length > 0
                        onClicked: {
                            Api.saveMemory(memTitle.text.trim(), memBody.text.trim(), "");
                            memTitle.text = "";
                            memBody.text = "";
                        }
                    }
                }
            }
        }

        Repeater {
            model: Api.aiMemories
            delegate: StudioCard {
                id: mCard
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: mCardCol.implicitHeight + 20
                ColumnLayout {
                    id: mCardCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: mCard.modelData.title || mCard.modelData.filename
                            textFormat: Text.PlainText
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.DemiBold; color: Theme.textPrimary
                            elide: Text.ElideRight
                        }
                        Text {
                            text: mCard.modelData.filename
                            textFormat: Text.PlainText
                            font.family: Theme.fontMono; font.pixelSize: 10; color: Theme.textMuted
                        }
                        StudioIconBtn {
                            icon: "󰆴"
                            size: 24; iconSize: 12; danger: true
                            onClicked: Api.deleteMemory(mCard.modelData.filename)
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: mCard.modelData.content || ""
                        textFormat: Text.PlainText
                        font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary
                        wrapMode: Text.WordWrap
                        maximumLineCount: 4
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }
}
