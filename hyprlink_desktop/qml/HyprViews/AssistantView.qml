import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Item {
    id: root

    property bool showSidebar: true
    property string subPanel: "" // "", "settings", "memory", "models"

    // ---- Onboarding state when AI Assistant is disabled -------------------
    Item {
        anchors.fill: parent
        visible: !Api.aiEnabled

        StudioCard {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 440)
            implicitHeight: offCol.implicitHeight + 48

            ColumnLayout {
                id: offCol
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 26 }
                spacing: 12

                Rectangle {
                    Layout.alignment: Qt.AlignHCenter
                    width: 52; height: 52; radius: 16
                    color: Theme.alpha(Theme.accent, 0.16)
                    border.width: 1
                    border.color: Theme.alpha(Theme.accent, 0.45)
                    Text {
                        anchors.centerIn: parent
                        text: "󰚩"
                        font.family: Theme.fontMono
                        font.pixelSize: 26
                        color: Theme.accent
                    }
                }

                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "AI Assistant is Disabled"
                    font.family: Theme.fontSans
                    font.pixelSize: 18
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }

                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "Built-in standalone AI chat supporting OpenAI OAuth (ChatGPT/Codex), OpenAI API, Google Gemini, Ollama, OpenRouter, persistent Markdown memory, and shared sessions with your Android phone."
                    font.family: Theme.fontSans
                    font.pixelSize: 12
                    color: Theme.textSecondary
                    wrapMode: Text.WordWrap
                    lineHeight: 1.35
                }

                StudioButton {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 6
                    text: "Enable AI Assistant"
                    icon: "󰐊"
                    primary: true
                    onClicked: Api.runAction("set_ai_enabled", { enabled: true })
                }
            }
        }
    }

    // ---- Main enabled split layout ----------------------------------------
    RowLayout {
        anchors.fill: parent
        spacing: 0
        visible: Api.aiEnabled

        AssistantSessionsSidebar {
            visible: root.showSidebar
            Layout.preferredWidth: 214
            Layout.fillHeight: true
            onSessionSelected: root.subPanel = ""
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            // Top toolbar
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 48
                color: Theme.bgBase

                Rectangle {
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: 1
                    color: Theme.alpha(Theme.borderSubtle, 0.75)
                }

                RowLayout {
                    anchors { fill: parent; leftMargin: 12; rightMargin: 12 }
                    spacing: 8

                    StudioIconBtn {
                        icon: root.showSidebar ? "󰨂" : "󰨃"
                        active: root.showSidebar
                        tooltip: "Toggle chat list"
                        onClicked: root.showSidebar = !root.showSidebar
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.subPanel === "settings" ? "AI Provider & Credentials"
                            : root.subPanel === "memory" ? "Persistent Memory (~/ai-memory)"
                            : root.subPanel === "models" ? "Select Model"
                            : (Api.aiSession.title || "New Chat")
                        textFormat: Text.PlainText
                        font.family: Theme.fontSans
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                        elide: Text.ElideRight
                    }

                    StudioChip {
                        icon: "󰚩"
                        text: Api.aiConfig.model || "Model"
                        active: root.subPanel === "models"
                        onClicked: root.subPanel = (root.subPanel === "models" ? "" : "models")
                    }

                    StudioIconBtn {
                        icon: "󰍛"
                        active: root.subPanel === "memory"
                        tooltip: "Memories"
                        onClicked: root.subPanel = (root.subPanel === "memory" ? "" : "memory")
                    }

                    StudioIconBtn {
                        icon: "󰒓"
                        active: root.subPanel === "settings"
                        tooltip: "AI Credentials & Provider Settings"
                        onClicked: root.subPanel = (root.subPanel === "settings" ? "" : "settings")
                    }
                }
            }

            AssistantSettingsPanel {
                visible: root.subPanel === "settings" || root.subPanel === "models"
                mode: root.subPanel === "models" ? "models" : "settings"
                Layout.fillWidth: true
                Layout.fillHeight: true
                onCloseRequested: root.subPanel = ""
            }

            AssistantMemoryPanel {
                visible: root.subPanel === "memory"
                Layout.fillWidth: true
                Layout.fillHeight: true
                onCloseRequested: root.subPanel = ""
            }

            AssistantChatPanel {
                visible: root.subPanel === ""
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
        }
    }
}
