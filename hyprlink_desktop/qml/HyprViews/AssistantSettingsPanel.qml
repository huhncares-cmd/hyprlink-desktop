import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Item {
    id: panel

    property string mode: "settings" // "settings" or "models"
    signal closeRequested()

    readonly property var providerModelList: {
        const prov = (Api.aiConfig && Api.aiConfig.provider) || "openai_oauth";
        return (Api.aiModels && Api.aiModels[prov]) ? Api.aiModels[prov] : [];
    }

    // ---- Model Picker -----------------------------------------------------
    Flickable {
        visible: panel.mode === "models"
        anchors.fill: parent
        contentWidth: width
        contentHeight: modCol.implicitHeight + 32
        clip: true
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        ColumnLayout {
            id: modCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: "Provider: " + (Api.aiConfig.provider || "openai_oauth")
                    font.family: Theme.fontSans
                    font.pixelSize: 12
                    color: Theme.textMuted
                }
                StudioButton {
                    text: "Refresh Models"
                    icon: "󰑐"
                    compact: true
                    onClicked: Api.refreshAiModels()
                }
                StudioButton {
                    text: "Back"
                    compact: true
                    onClicked: panel.closeRequested()
                }
            }

            Repeater {
                model: panel.providerModelList
                delegate: Rectangle {
                    id: mRow
                    required property var modelData
                    readonly property bool selected: Api.aiConfig.model === modelData.id
                    Layout.fillWidth: true
                    implicitHeight: 42
                    radius: Theme.radiusSm
                    color: selected ? Theme.alpha(Theme.accent, 0.16) : (mMa.containsMouse ? Theme.bgHover : Theme.bgSurface)
                    border.width: 1
                    border.color: selected ? Theme.alpha(Theme.accent, 0.55) : Theme.borderSubtle

                    RowLayout {
                        anchors { fill: parent; leftMargin: 12; rightMargin: 12 }
                        Text {
                            Layout.fillWidth: true
                            text: mRow.modelData.label || mRow.modelData.id
                            textFormat: Text.PlainText
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: mRow.selected ? Font.DemiBold : Font.Normal
                            color: Theme.textPrimary
                        }
                        Text {
                            text: mRow.modelData.id
                            textFormat: Text.PlainText
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textMuted
                        }
                    }
                    MouseArea {
                        id: mMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            Api.saveAiConfig({ model: mRow.modelData.id }, "Model set to " + mRow.modelData.id);
                            panel.closeRequested();
                        }
                    }
                }
            }
        }
    }

    // ---- Provider & Credentials -------------------------------------------
    Flickable {
        visible: panel.mode === "settings"
        anchors.fill: parent
        contentWidth: width
        contentHeight: credCol.implicitHeight + 36
        clip: true
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        ColumnLayout {
            id: credCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
            spacing: 14

            StudioCard {
                Layout.fillWidth: true
                implicitHeight: provCol.implicitHeight + 24
                ColumnLayout {
                    id: provCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                    spacing: 10
                    Text {
                        text: "Active Provider"
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: [
                                { id: "openai_oauth", label: "OpenAI OAuth" },
                                { id: "openai_api", label: "OpenAI API" },
                                { id: "gemini_api", label: "Google Gemini" },
                                { id: "custom", label: "Custom / Ollama / OpenRouter" }
                            ]
                            delegate: StudioChip {
                                required property var modelData
                                text: modelData.label
                                active: Api.aiConfig.provider === modelData.id
                                onClicked: Api.saveAiConfig({ provider: modelData.id }, "Provider: " + modelData.label)
                            }
                        }
                    }
                }
            }

            StudioCard {
                Layout.fillWidth: true
                implicitHeight: oaCol.implicitHeight + 24
                RowLayout {
                    id: oaCol
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            text: "OpenAI OAuth (ChatGPT / Codex)"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            text: Api.aiOauth.connected
                                ? ("Connected · " + (Api.aiOauth.email || "OpenAI") + (Api.aiOauth.plan ? " (" + Api.aiOauth.plan + ")" : ""))
                                : "Not connected — sign in via browser OAuth PKCE"
                            textFormat: Text.PlainText
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Api.aiOauth.connected ? Theme.success : Theme.textMuted
                        }
                    }
                    StudioButton {
                        text: Api.oauthBusy ? "Waiting for browser…" : (Api.aiOauth.connected ? "Re-authenticate" : "Sign in with OpenAI")
                        icon: "󰌋"
                        primary: !Api.aiOauth.connected
                        compact: true
                        enabled: !Api.oauthBusy
                        onClicked: Api.startOpenAiOAuth()
                    }
                }
            }

            StudioCard {
                Layout.fillWidth: true
                implicitHeight: keysCol.implicitHeight + 26
                ColumnLayout {
                    id: keysCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                    spacing: 10

                    Text {
                        text: "API Keys & Custom Endpoint"
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Leave a key blank to keep the currently saved key. Keys are stored locally with mode 0600."
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textMuted
                        wrapMode: Text.WordWrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "OpenAI API Key"; font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary; Layout.fillWidth: true }
                        Text {
                            visible: Boolean(Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.openai_api)
                            text: "● Configured"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.success
                        }
                    }
                    StudioInput {
                        id: openaiKeyInput
                        Layout.fillWidth: true
                        password: true
                        mono: true
                        placeholder: (Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.openai_api) ? "•••••••• (leave empty to keep)" : "sk-..."
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Gemini API Key"; font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary; Layout.fillWidth: true }
                        Text {
                            visible: Boolean(Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.gemini_api)
                            text: "● Configured"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.success
                        }
                    }
                    StudioInput {
                        id: geminiKeyInput
                        Layout.fillWidth: true
                        password: true
                        mono: true
                        placeholder: (Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.gemini_api) ? "•••••••• (leave empty to keep)" : "AIza..."
                    }

                    Text { text: "Custom Endpoint Base URL (Ollama / OpenRouter / LM Studio)"; font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary }
                    StudioInput {
                        id: customUrlInput
                        Layout.fillWidth: true
                        mono: true
                        text: Api.aiConfig.base_url || "https://api.openai.com/v1"
                        placeholder: "http://localhost:11434/v1"
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Custom API Key (optional for Ollama)"; font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.textSecondary; Layout.fillWidth: true }
                        Text {
                            visible: Boolean(Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.custom)
                            text: "● Configured"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.success
                        }
                    }
                    StudioInput {
                        id: customKeyInput
                        Layout.fillWidth: true
                        password: true
                        mono: true
                        placeholder: (Api.aiConfig.api_keys_set && Api.aiConfig.api_keys_set.custom) ? "•••••••• (leave empty to keep)" : "Optional API key"
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.topMargin: 4
                        Item { Layout.fillWidth: true }
                        StudioButton {
                            text: "Back to Chat"
                            compact: true
                            onClicked: panel.closeRequested()
                        }
                        StudioButton {
                            text: "Save Credentials"
                            icon: "󰆓"
                            primary: true
                            compact: true
                            onClicked: {
                                const keys = {};
                                if (openaiKeyInput.text.trim()) keys.openai_api = openaiKeyInput.text.trim();
                                if (geminiKeyInput.text.trim()) keys.gemini_api = geminiKeyInput.text.trim();
                                if (customKeyInput.text.trim()) keys.custom = customKeyInput.text.trim();
                                const patch = { base_url: customUrlInput.text.trim() };
                                if (Object.keys(keys).length > 0) patch.api_keys = keys;
                                Api.saveAiConfig(patch, "AI credentials saved");
                                openaiKeyInput.text = "";
                                geminiKeyInput.text = "";
                                customKeyInput.text = "";
                            }
                        }
                    }
                }
            }
        }
    }
}
