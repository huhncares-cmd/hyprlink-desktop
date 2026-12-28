import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Notes the assistant reads in every chat (~/ai-memory/*.md).
Page {
    id: panel
    signal closed()
    title: I18n.tr("Memory")
    actions: Button { text: I18n.tr("Back to chat"); icon: "arrow_back"; onClicked: panel.closed() }

    UiText {
        Layout.fillWidth: true
        Layout.leftMargin: 4
        Layout.bottomMargin: 6
        wrapMode: Text.WordWrap
        muted: true
        text: I18n.tr("The assistant uses these notes in every chat. They are stored in ~/ai-memory.")
    }
    Group {
        GroupBox {
            TextField { id: noteTitle; Layout.fillWidth: true; placeholder: I18n.tr("Title") }
            TextBox { id: noteBody; Layout.fillWidth: true; minHeight: 96; placeholder: I18n.tr("What should the assistant keep in mind?") }
            Button {
                Layout.alignment: Qt.AlignRight
                text: I18n.tr("Save note")
                icon: "save"
                primary: true
                enabled: noteTitle.text.trim() !== "" && noteBody.text.trim() !== ""
                onClicked: {
                    Api.saveMemory(noteTitle.text.trim(), noteBody.text.trim(), "");
                    noteTitle.text = "";
                    noteBody.text = "";
                }
            }
        }
        Repeater {
            model: Api.aiMemories
            delegate: ListItem {
                id: note
                required property var modelData
                title: modelData.title || modelData.filename
                subtitle: String(modelData.content || "").replace(/\s+/g, " ").trim()
                subtitleLines: 3
                IconButton { icon: "delete_outline"; danger: true; hint: I18n.tr("Delete {name}", { name: note.modelData.filename }); onClicked: Api.deleteMemory(note.modelData.filename) }
            }
        }
    }
}
