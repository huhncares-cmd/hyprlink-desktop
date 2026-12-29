import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Provider, model and keys.
Page {
    id: panel
    signal closed()
    title: I18n.tr("Assistant settings")
    actions: Button { text: I18n.tr("Back to chat"); icon: "arrow_back"; onClicked: panel.closed() }

    readonly property string provider: Api.aiConfig.provider || "openai_oauth"
    readonly property var savedKeys: Api.aiConfig.api_keys_set || ({})

    function saveKeys() {
        const keys = {};
        if (openaiKey.text.trim()) keys.openai_api = openaiKey.text.trim();
        if (geminiKey.text.trim()) keys.gemini_api = geminiKey.text.trim();
        if (customKey.text.trim()) keys.custom = customKey.text.trim();
        const patch = { base_url: customUrl.text.trim() };
        if (Object.keys(keys).length > 0) patch.api_keys = keys;
        Api.saveAiConfig(patch, I18n.tr("Saved"));
        openaiKey.text = "";
        geminiKey.text = "";
        customKey.text = "";
    }

    Heading { title: I18n.tr("Provider") }
    Segmented {
        segmentHeight: 48
        base: Theme.container
        current: panel.provider
        options: [
            { value: "openai_oauth", label: "ChatGPT" },
            { value: "openai_api", label: "OpenAI" },
            { value: "gemini_api", label: "Gemini" },
            { value: "custom", label: I18n.tr("Custom") }
        ]
        onPicked: (value) => Api.saveAiConfig({ provider: value }, "")
    }

    component KeyField: TextField {
        property bool saved: false
        Layout.fillWidth: true
        password: true
        placeholder: saved ? I18n.tr("Saved. Enter a new key to replace it.") : I18n.tr("API key")
        onAccepted: panel.saveKeys()
    }

    UiText {
        Layout.fillWidth: true
        visible: panel.provider === "openai_oauth"
        text: I18n.tr("Uses the sign-in of the Codex CLI. OpenAI doesn't support this in other apps and may block it. An API key always works.")
        muted: true
        size: 14
        wrapMode: Text.WordWrap
    }
    Group {
        Layout.topMargin: 6
        ListItem {
            visible: panel.provider === "openai_oauth"
            title: Api.aiOauth.connected ? I18n.tr("Signed in") : I18n.tr("Sign in with ChatGPT")
            subtitle: Api.aiOauth.connected ? (Api.aiOauth.email || "OpenAI") + (Api.aiOauth.plan ? ", " + Api.aiOauth.plan : "") : I18n.tr("Opens your browser. HyprLink never sees your password.")
            subtitleLines: 2
            Button {
                text: Api.oauthBusy ? I18n.tr("Waiting for the browser…") : Api.aiOauth.connected ? I18n.tr("Sign in again") : I18n.tr("Sign in")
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
            UiText { Layout.fillWidth: true; text: I18n.tr("Works with any OpenAI-compatible server, such as Ollama, LM Studio or OpenRouter."); muted: true; size: 14; wrapMode: Text.WordWrap }
            TextField { id: customUrl; Layout.fillWidth: true; mono: true; text: Api.aiConfig.base_url || "https://api.openai.com/v1"; placeholder: "http://localhost:11434/v1"; onAccepted: panel.saveKeys() }
            KeyField { id: customKey; saved: Boolean(panel.savedKeys.custom); placeholder: saved ? I18n.tr("Saved. Enter a new key to replace it.") : I18n.tr("API key (optional)") }
        }
        ListItem {
            visible: panel.provider !== "openai_oauth"
            title: I18n.tr("Keys are stored on this PC")
            subtitle: I18n.tr("Only your user account can read them")
            subtitleLines: 2
            Button { text: I18n.tr("Save"); primary: true; onClicked: panel.saveKeys() }
        }
    }

    Heading {
        title: I18n.tr("Model")
        IconButton { icon: "refresh"; size: 34; hint: I18n.tr("Refresh list"); onClicked: Api.refreshAiModels() }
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
            UiText { Layout.fillWidth: true; text: I18n.tr("No models yet. Sign in or save an API key, then refresh the list."); muted: true; size: 14; wrapMode: Text.WordWrap }
        }
    }
}
