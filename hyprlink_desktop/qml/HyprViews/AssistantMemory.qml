import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Notes the assistant reads in every chat (~/ai-memory/*.md).
Page {
    id: panel
    signal closed()
    title: "Memory"
    actions: Button { text: "Back to chat"; icon: "arrow_back"; onClicked: panel.closed() }

    UiText {
        Layout.fillWidth: true
        Layout.leftMargin: 4
        Layout.bottomMargin: 6
        wrapMode: Text.WordWrap
        muted: true
        text: "The assistant reads these notes in every chat. They are plain files in ~/ai-memory."
    }
    Group {
        GroupBox {
            TextField { id: noteTitle; Layout.fillWidth: true; placeholder: "Title of a new note" }
            TextBox { id: noteBody; Layout.fillWidth: true; minHeight: 96; placeholder: "What should the assistant remember?" }
            Button {
                Layout.alignment: Qt.AlignRight
                text: "Save note"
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
                IconButton { icon: "delete_outline"; danger: true; hint: "Delete " + note.modelData.filename; onClicked: Api.deleteMemory(note.modelData.filename) }
            }
        }
    }
}
