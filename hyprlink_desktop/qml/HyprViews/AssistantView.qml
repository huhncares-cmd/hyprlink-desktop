import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Item {
    id: root

    property string panel: ""            // "", "chats" (narrow windows), "memory", "setup"
    readonly property bool wide: width > 700
    readonly property string modelLabel: {
        const id = Api.aiConfig.model || "";
        const known = (Api.aiModels[Api.aiConfig.provider] || []).find(m => m.id === id);
        return known ? known.label || id : id || "Model";
    }

    // ---- switched off ---------------------------------------------------------------
    ColumnLayout {
        visible: !Api.aiEnabled
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 60)
        spacing: 14
        UiText { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: "Assistant"; title: true; size: 30 }
        UiText {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            muted: true
            text: "Chat with ChatGPT, Gemini or a model on your own computer, here and on your phone. It is off until you switch it on, and it asks before it runs a command."
        }
        Button {
            Layout.alignment: Qt.AlignHCenter
            Layout.topMargin: 8
            implicitHeight: 52
            text: "Switch on"
            primary: true
            onClicked: Api.runAction("set_ai_enabled", { enabled: true })
        }
    }

    RowLayout {
        visible: Api.aiEnabled && (root.panel === "" || root.panel === "chats")
        anchors.fill: parent
        spacing: 0

        AssistantChats {
            visible: root.wide || root.panel === "chats"
            Layout.preferredWidth: 236
            Layout.fillWidth: !root.wide
            Layout.fillHeight: true
            Layout.margins: 20
            Layout.topMargin: 24
            Layout.rightMargin: root.wide ? 0 : 20
            onOpened: root.panel = ""
        }

        ColumnLayout {
            visible: root.wide || root.panel !== "chats"
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 26
                Layout.rightMargin: 20
                Layout.topMargin: 24
                Layout.minimumHeight: 48
                spacing: 6
                IconButton { visible: !root.wide; icon: "arrow_back"; hint: "All chats"; onClicked: root.panel = "chats" }
                UiText { Layout.fillWidth: true; text: Api.aiSession.title && Api.aiSession.title !== "New Chat" ? Api.aiSession.title : "New chat"; title: true; size: 24 }
                Button { text: root.modelLabel; onClicked: root.panel = "setup" }
                IconButton { icon: "psychology"; iconSize: 24; hint: "Memory"; onClicked: root.panel = "memory" }
                IconButton { icon: "tune"; hint: "Provider, model and keys"; onClicked: root.panel = "setup" }
                IconButton { visible: Api.aiHistory.length > 0; icon: "delete_sweep"; danger: true; hint: "Empty this chat"; onClicked: Api.aiSessionAction("clear", "", "") }
            }
            AssistantChat { Layout.fillWidth: true; Layout.fillHeight: true }
        }
    }

    AssistantMemory { visible: Api.aiEnabled && root.panel === "memory"; anchors.fill: parent; onClosed: root.panel = "" }
    AssistantSetup { visible: Api.aiEnabled && root.panel === "setup"; anchors.fill: parent; onClosed: root.panel = "" }
}
