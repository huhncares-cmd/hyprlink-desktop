import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

ColumnLayout {
    id: root
    spacing: 0

    property string query: ""

    readonly property var filtered: {
        const list = Api.clipboard || [];
        const q = root.query.trim().toLowerCase();
        if (!q) return list;
        return list.filter(function(item) {
            return String(item.text || "").toLowerCase().indexOf(q) >= 0;
        });
    }

    // ---- Header -----------------------------------------------------------
    Item {
        Layout.fillWidth: true
        implicitHeight: headCol.implicitHeight + 28

        ColumnLayout {
            id: headCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20; bottomMargin: 10 }
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: "Clipboard"
                        font.family: Theme.fontSans
                        font.pixelSize: 20
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Shared clipboard history between your desktop and phone"
                        font.family: Theme.fontSans
                        font.pixelSize: 12
                        color: Theme.textMuted
                        elide: Text.ElideRight
                    }
                }
                StudioButton {
                    Layout.alignment: Qt.AlignVCenter
                    text: "Send Current to Phone"
                    icon: "󰅍"
                    primary: true
                    compact: true
                    onClicked: Api.runAction("send_clipboard")
                }
            }

            StudioInput {
                Layout.fillWidth: true
                placeholder: "Filter clipboard history…"
                onEdited: (val) => root.query = val
            }
        }
    }

    // ---- List -------------------------------------------------------------
    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        leftMargin: 20
        rightMargin: 20
        bottomMargin: 20
        spacing: 8
        clip: true
        model: root.filtered

        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        delegate: StudioCard {
            id: cCard
            required property var modelData
            width: ListView.view ? (ListView.view.width - 40) : 400
            implicitHeight: cRow.implicitHeight + 20

            RowLayout {
                id: cRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                spacing: 10

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: String(cCard.modelData.text || "").replace(/\s+/g, " ").trim()
                        textFormat: Text.PlainText
                        font.family: Theme.fontMono
                        font.pixelSize: 12
                        color: Theme.textPrimary
                        wrapMode: Text.WrapAnywhere
                        maximumLineCount: 3
                        elide: Text.ElideRight
                    }
                    Text {
                        text: (cCard.modelData.source || "desktop") + (cCard.modelData.time ? " · " + cCard.modelData.time : "")
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textMuted
                    }
                }

                StudioIconBtn {
                    icon: "󰆏"
                    tooltip: "Copy"
                    onClicked: Api.runAction("copy_text", { text: cCard.modelData.text || "" })
                }
                StudioIconBtn {
                    icon: "󰄜"
                    tooltip: "Send to Phone"
                    onClicked: Api.runAction("send_clip_item", { text: cCard.modelData.text || "" })
                }
            }
        }

        Text {
            anchors.centerIn: parent
            visible: root.filtered.length === 0
            text: root.query ? "No matching clipboard entries" : "Clipboard history is empty"
            font.family: Theme.fontSans
            font.pixelSize: 13
            color: Theme.textMuted
        }
    }
}
