import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Rectangle {
    id: sidebar

    signal sessionSelected()

    property string sessionQuery: ""
    property string renamingId: ""
    property string renameDraft: ""

    readonly property var filteredSessions: {
        const list = Api.aiSessions || [];
        const q = sidebar.sessionQuery.trim().toLowerCase();
        if (!q) return list;
        return list.filter(function(s) {
            return String(s.title || "").toLowerCase().indexOf(q) >= 0
                || String(s.preview || "").toLowerCase().indexOf(q) >= 0;
        });
    }

    color: Theme.bgSurface

    Rectangle {
        anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
        width: 1
        color: Theme.alpha(Theme.borderSubtle, 0.8)
    }

    ColumnLayout {
        anchors { fill: parent; margins: 10 }
        spacing: 8

        StudioButton {
            Layout.fillWidth: true
            text: "New Chat"
            icon: "󰐕"
            primary: true
            compact: true
            onClicked: {
                sidebar.sessionSelected();
                Api.aiSessionAction("new", "", "");
            }
        }

        StudioInput {
            Layout.fillWidth: true
            implicitHeight: 30
            placeholder: "Search chats…"
            onEdited: (v) => sidebar.sessionQuery = v
        }

        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 4
            model: sidebar.filteredSessions

            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            delegate: Rectangle {
                id: sRow
                required property var modelData
                readonly property bool isCurrent: modelData.id === Api.aiSession.id
                readonly property bool isRenaming: sidebar.renamingId === modelData.id

                width: ListView.view ? ListView.view.width : 190
                implicitHeight: isRenaming ? 40 : 48
                radius: Theme.radiusSm
                color: isCurrent
                    ? Theme.alpha(Theme.accent, 0.16)
                    : (sMa.containsMouse ? Theme.bgHover : "transparent")
                border.width: isCurrent ? 1 : 0
                border.color: Theme.alpha(Theme.accent, 0.45)

                MouseArea {
                    id: sMa
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (!sRow.isRenaming) {
                            sidebar.sessionSelected();
                            Api.aiSessionAction("switch", sRow.modelData.id, "");
                        }
                    }
                }

                RowLayout {
                    visible: !sRow.isRenaming
                    anchors { fill: parent; leftMargin: 9; rightMargin: 4 }
                    spacing: 4

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: sRow.modelData.title || "New Chat"
                            textFormat: Text.PlainText
                            font.family: Theme.fontSans
                            font.pixelSize: 12
                            font.weight: sRow.isCurrent ? Font.DemiBold : Font.Normal
                            color: sRow.isCurrent ? Theme.textPrimary : Theme.textSecondary
                            elide: Text.ElideRight
                        }
                        Text {
                            Layout.fillWidth: true
                            text: (sRow.modelData.count || 0) + " msgs"
                            font.family: Theme.fontMono
                            font.pixelSize: 10
                            color: Theme.textMuted
                        }
                    }

                    StudioIconBtn {
                        visible: sMa.containsMouse || sRow.isCurrent
                        icon: "󰏫"
                        size: 24
                        iconSize: 12
                        tooltip: "Rename"
                        onClicked: {
                            sidebar.renamingId = sRow.modelData.id;
                            sidebar.renameDraft = sRow.modelData.title || "";
                        }
                    }
                    StudioIconBtn {
                        visible: sMa.containsMouse || sRow.isCurrent
                        icon: "󰆴"
                        size: 24
                        iconSize: 12
                        danger: true
                        tooltip: "Delete chat"
                        onClicked: Api.aiSessionAction("delete", sRow.modelData.id, "")
                    }
                }

                RowLayout {
                    visible: sRow.isRenaming
                    anchors { fill: parent; margins: 4 }
                    spacing: 4
                    StudioInput {
                        Layout.fillWidth: true
                        implicitHeight: 30
                        text: sidebar.renameDraft
                        onEdited: (v) => sidebar.renameDraft = v
                        onAccepted: {
                            Api.aiSessionAction("rename", sRow.modelData.id, sidebar.renameDraft);
                            sidebar.renamingId = "";
                        }
                    }
                    StudioIconBtn {
                        icon: "󰄬"
                        size: 26
                        iconSize: 13
                        active: true
                        onClicked: {
                            Api.aiSessionAction("rename", sRow.modelData.id, sidebar.renameDraft);
                            sidebar.renamingId = "";
                        }
                    }
                }
            }
        }
    }
}
