import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Provider, model and keys.
Page {
    id: panel
    signal closed()
    title: "Assistant settings"
    actions: Button { text: "Back to chat"; icon: "arrow_back"; onClicked: panel.closed() }

    readonly property string provider: Api.aiConfig.provider || "openai_oauth"
    readonly property var savedKeys: Api.aiConfig.api_keys_set || ({})

    function saveKeys() {
        const keys = {};
        if (openaiKey.text.trim()) keys.openai_api = openaiKey.text.trim();
        if (geminiKey.text.trim()) keys.gemini_api = geminiKey.text.trim();
        if (customKey.text.trim()) keys.custom = customKey.text.trim();
        const patch = { base_url: customUrl.text.trim() };
        if (Object.keys(keys).length > 0) patch.api_keys = keys;
        Api.saveAiConfig(patch, "Saved");
        openaiKey.text = "";
        geminiKey.text = "";
        customKey.text = "";
    }

    Heading { title: "Provider" }
    Segmented {
        segmentHeight: 48
        base: Theme.container
        current: panel.provider
        options: [
            { value: "openai_oauth", label: "ChatGPT" },
            { value: "openai_api", label: "OpenAI" },
            { value: "gemini_api", label: "Gemini" },
            { value: "custom", label: "Your own" }
        ]
        onPicked: (value) => Api.saveAiConfig({ provider: value }, "")
    }

    component KeyField: TextField {
        property bool saved: false
        Layout.fillWidth: true
        password: true
        placeholder: saved ? "Saved. Enter a new key to replace it." : "API key"
        onAccepted: panel.saveKeys()
    }

    Group {
        Layout.topMargin: 6
        ListItem {
            visible: panel.provider === "openai_oauth"
            title: Api.aiOauth.connected ? "Signed in" : "Sign in with your ChatGPT account"
            subtitle: Api.aiOauth.connected ? (Api.aiOauth.email || "OpenAI") + (Api.aiOauth.plan ? ", " + Api.aiOauth.plan : "") : "Opens your browser. HyprLink never sees your password."
            subtitleLines: 2
            Button {
                text: Api.oauthBusy ? "Waiting for the browser" : Api.aiOauth.connected ? "Sign in again" : "Sign in"
                primary: !Api.aiOauth.connected
                busy: Api.oauthBusy
                onClicked: Api.startOpenAiOAuth()
            }
        }
        GroupBox {
            visible: panel.provider === "openai_api"
            KeyField { id: openaiKey; saved: Boolean(panel.savedKeys.openai_api) }
        }
        GroupBox {
            visible: panel.provider === "gemini_api"
            KeyField { id: geminiKey; saved: Boolean(panel.savedKeys.gemini_api) }
        }
        GroupBox {
            visible: panel.provider === "custom"
            UiText { Layout.fillWidth: true; text: "Any server that speaks the OpenAI API, for example Ollama, LM Studio or OpenRouter."; muted: true; size: 14; wrapMode: Text.WordWrap }
            TextField { id: customUrl; Layout.fillWidth: true; mono: true; text: Api.aiConfig.base_url || "https://api.openai.com/v1"; placeholder: "http://localhost:11434/v1"; onAccepted: panel.saveKeys() }
            KeyField { id: customKey; saved: Boolean(panel.savedKeys.custom); placeholder: saved ? "Saved. Enter a new key to replace it." : "API key, if the server needs one" }
        }
        ListItem {
            visible: panel.provider !== "openai_oauth"
            title: "Keys stay on this PC"
            subtitle: "Only your user account can read the file they are saved in."
            subtitleLines: 2
            Button { text: "Save"; primary: true; onClicked: panel.saveKeys() }
        }
    }

    Heading {
        title: "Model"
        IconButton { icon: "refresh"; size: 34; hint: "Load the list again"; onClicked: Api.refreshAiModels() }
    }
    Group {
        Repeater {
            model: Api.aiModels[panel.provider] || []
            delegate: ListItem {
                required property var modelData
                title: modelData.label || modelData.id
                subtitle: modelData.label && modelData.label !== modelData.id ? modelData.id : ""
                interactive: true
                selected: modelData.id === Api.aiConfig.model
                onClicked: Api.saveAiConfig({ model: modelData.id }, "")
            }
        }
        GroupBox {
            visible: (Api.aiModels[panel.provider] || []).length === 0
            UiText { Layout.fillWidth: true; text: "No models yet. Sign in or save a key, then load the list."; muted: true; size: 14; wrapMode: Text.WordWrap }
        }
    }
}
