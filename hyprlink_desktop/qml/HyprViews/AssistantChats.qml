import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// List of all chats, shared with the phone.
ColumnLayout {
    id: panel
    property string query: ""
    property string renaming: ""
    property string draft: ""
    signal opened()
    spacing: 10

    readonly property var chats: {
        const q = query.trim().toLowerCase();
        if (!q) return Api.aiSessions;
        return Api.aiSessions.filter(s => (String(s.title || "") + " " + String(s.preview || "")).toLowerCase().indexOf(q) >= 0);
    }
    function finishRename() {
        if (draft.trim()) Api.aiSessionAction("rename", renaming, draft.trim());
        renaming = "";
    }

    Button {
        Layout.fillWidth: true
        implicitHeight: 48
        text: I18n.tr("New chat")
        icon: "add"
        primary: true
        onClicked: {
            panel.opened();
            Api.aiSessionAction("new", "", "");
        }
    }
    TextField { Layout.fillWidth: true; icon: "search"; placeholder: I18n.tr("Search"); onEdited: (value) => panel.query = value }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true
        ListView {
            id: list
            anchors.fill: parent
            clip: true
            spacing: 3
            boundsBehavior: Flickable.StopAtBounds
            model: panel.chats
            delegate: ListItem {
                id: chat
                required property var modelData
                required property int index
                readonly property bool editing: panel.renaming === modelData.id

                width: list.width
                first: index === 0
                last: index === list.count - 1
                interactive: !editing
                selected: modelData.id === Api.aiSession.id && !editing
                title: editing ? "" : Api.chatTitle(modelData.title)
                subtitle: editing ? "" : modelData.count === 1 ? I18n.tr("1 message") : I18n.tr("{n} messages", { n: modelData.count || 0 })
                onClicked: {
                    panel.opened();
                    Api.aiSessionAction("switch", modelData.id, "");
                }

                IconButton {
                    visible: !chat.editing && (chat.hovered || chat.selected)
                    icon: "edit"
                    size: 30
                    ink: chat.ink
                    hint: I18n.tr("Rename")
                    onClicked: { panel.draft = chat.modelData.title || ""; panel.renaming = chat.modelData.id; }
                }
                IconButton {
                    visible: !chat.editing && (chat.hovered || chat.selected)
                    icon: "delete_outline"
                    size: 30
                    ink: chat.ink
                    danger: true
                    hint: I18n.tr("Delete")
                    onClicked: Api.aiSessionAction("delete", chat.modelData.id, "")
                }
                TextField {
                    visible: chat.editing
                    Layout.preferredWidth: chat.width - 32
                    Layout.leftMargin: -14
                    implicitHeight: 42
                    onVisibleChanged: if (visible) { text = panel.draft; focusInput(); }
                    onEdited: (value) => panel.draft = value
                    onAccepted: panel.finishRename()
                    onCancelled: panel.renaming = ""
                }
            }
        }
        ScrollHandle { view: list }
    }
}
