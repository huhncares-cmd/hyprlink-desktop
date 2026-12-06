import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Item {
    id: root

    property bool showSidebar: true
    property string subPanel: ""          // "", "settings", "memory", "models"
    property string sessionQuery: ""
    property string renamingId: ""
    property string renameDraft: ""

    readonly property var filteredSessions: {
        const list = Api.aiSessions || [];
        const q = root.sessionQuery.trim().toLowerCase();
        if (!q) return list;
        return list.filter(function(s) {
            return String(s.title || "").toLowerCase().indexOf(q) >= 0
                || String(s.preview || "").toLowerCase().indexOf(q) >= 0;
        });
    }

    readonly property var providerModelList: {
        const prov = (Api.aiConfig && Api.aiConfig.provider) || "openai_oauth";
        return (Api.aiModels && Api.aiModels[prov]) ? Api.aiModels[prov] : [];
    }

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

        // ==== LEFT: Sessions Sidebar =======================================
        Rectangle {
            visible: root.showSidebar
            Layout.preferredWidth: 214
            Layout.fillHeight: true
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
                        root.subPanel = "";
                        Api.aiSessionAction("new", "", "");
                    }
                }

                StudioInput {
                    Layout.fillWidth: true
                    implicitHeight: 30
                    placeholder: "Search chats…"
                    onEdited: (v) => root.sessionQuery = v
                }

                ListView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 4
                    model: root.filteredSessions

                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                    delegate: Rectangle {
                        id: sRow
                        required property var modelData
                        readonly property bool isCurrent: modelData.id === Api.aiSession.id
                        readonly property bool isRenaming: root.renamingId === modelData.id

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
                                    root.subPanel = "";
                                    Api.aiSessionAction("switch", sRow.modelData.id, "");
                                }
                            }
                        }

                        // Normal display row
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
                                    root.renamingId = sRow.modelData.id;
                                    root.renameDraft = sRow.modelData.title || "";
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

                        // Inline rename row
                        RowLayout {
                            visible: sRow.isRenaming
                            anchors { fill: parent; margins: 4 }
                            spacing: 4
                            StudioInput {
                                Layout.fillWidth: true
                                implicitHeight: 30
                                text: root.renameDraft
                                onEdited: (v) => root.renameDraft = v
                                onAccepted: {
                                    Api.aiSessionAction("rename", sRow.modelData.id, root.renameDraft);
                                    root.renamingId = "";
                                }
                            }
                            StudioIconBtn {
                                icon: "󰄬"
                                size: 26
                                iconSize: 13
                                active: true
                                onClicked: {
                                    Api.aiSessionAction("rename", sRow.modelData.id, root.renameDraft);
                                    root.renamingId = "";
                                }
                            }
                        }
                    }
                }
            }
        }

        // ==== RIGHT: Main Chat / Settings / Memory Pane ====================
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            // ---- Top toolbar ----------------------------------------------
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

            // ---- PANEL A: Model Picker ------------------------------------
            Flickable {
                visible: root.subPanel === "models"
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: width
                contentHeight: modCol.implicitHeight + 32
                clip: true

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
                            onClicked: root.subPanel = ""
                        }
                    }

                    Repeater {
                        model: root.providerModelList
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
                                    font.family: Theme.fontSans
                                    font.pixelSize: 13
                                    font.weight: mRow.selected ? Font.DemiBold : Font.Normal
                                    color: Theme.textPrimary
                                }
                                Text {
                                    text: mRow.modelData.id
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
                                    root.subPanel = "";
                                }
                            }
                        }
                    }
                }
            }

            // ---- PANEL B: AI Credentials & Provider Settings --------------
            Flickable {
                visible: root.subPanel === "settings"
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: width
                contentHeight: credCol.implicitHeight + 36
                clip: true
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: credCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                    spacing: 14

                    // Provider selector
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

                    // OpenAI OAuth card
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

                    // API Keys & Custom Endpoint card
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
                                    onClicked: root.subPanel = ""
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

            // ---- PANEL C: Persistent Memory Manager -----------------------
            Flickable {
                visible: root.subPanel === "memory"
                Layout.fillWidth: true
                Layout.fillHeight: true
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
                                StudioButton { text: "Back"; compact: true; onClicked: root.subPanel = "" }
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
                                        font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.DemiBold; color: Theme.textPrimary
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        text: mCard.modelData.filename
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

            // ---- PANEL D: Main Chat View ----------------------------------
            ColumnLayout {
                visible: root.subPanel === ""
                Layout.fillWidth: true
                Layout.fillHeight: true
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

                    // Empty chat prompt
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

                        // User bubble (right-aligned)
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

                        // Assistant message (left-aligned rich markdown)
                        ColumnLayout {
                            id: assistantCol
                            visible: !msgWrap.isUser
                            anchors { left: parent.left; right: parent.right }
                            spacing: 6

                            // Collapsible thinking & steps header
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

                            // Markdown blocks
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
                                        onLinkActivated: (link) => Qt.openUrlExternally(link)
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

                // Live streaming status bar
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
                            font.family: Theme.fontSans; font.pixelSize: 12; color: Theme.accent
                            elide: Text.ElideRight
                        }
                    }
                }

                // ---- Bottom Composer --------------------------------------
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
        }
    }
}
