pragma Singleton
import QtQuick

QtObject {
    id: api

    property string baseUrl: ""
    property string token: ""
    property string iconPath: ""
    property bool openSendFileOnStart: false
    property string initialPage: "overview"
    // Package version passed by gui.py (--version=); the literal is only a fallback and is
    // kept equal to hyprlink_desktop/version.py by tests/test_packaging.py.
    property string appVersion: "3.3.0"

    // Shared reactive application state
    property var daemon: ({ running: false, pid: null, port: 8765, ips: [], fingerprint: "", version: appVersion, auth_protocol: 2 })
    property var about: ({
        app_name: "HyprLink Desktop", version: appVersion, build_tag: "", auth_protocol: 2,
        license: "GPL-3.0-or-later", author: "Raphael Matjeschk",
        repo_url: "https://github.com/huhncares-cmd/hyprlink-desktop",
        android_repo_url: "https://github.com/huhncares-cmd/hyprlink",
        python_version: "", hostname: "", config_path: "", data_dir: ""
    })
    property var phone: ({ connected: false, name: "Smartphone", ip: "", battery: -1, charging: false, connection_type: "", adb_connected: false, adb_installed: true, scrcpy_installed: true, uinput_ready: true })
    property var notifications: []
    property var pendingPairs: []
    property var pairingSession: null
    property var devices: []
    property var clipboard: []
    property var settings: ({
        tray_icon: true, theme_sync: true, phone_notifications: true, allow_local_only_notifications: false, ai_enabled: false, language: "auto", language_active: "en", language_of_shell: false,
        strict_vault: false, vault_modules: ({}), vault_ttl: 1800,
        discovery: true, update_check: true, bind_host: "0.0.0.0", bind_exposure: "all", bind_candidates: [],
        modules: ({}), hyprland_mode: "auto", shared_dir: "", data_dir: "", config_path: "",
        uinput_ready: true, uinput_command: ""
    })
    // Update check (cache only; gui.py never blocks on the network) and app compatibility
    property var update: ({ enabled: true, current: appVersion, latest: "", available: false, important: false, ignorable: false, show_banner: false, url: "", checking: false, checked_at: 0, error: "", shell: ({}) })
    property var appCompat: []
    property var adbPairingServices: []
    property bool adbDiscovering: false

    // Shared reactive AI state
    property bool aiEnabled: false
    property var aiConfig: ({
        provider: "openai_oauth", model: "gpt-6.1-sol", base_url: "https://api.openai.com/v1",
        provider_models: ({}), screen_context: false, attach_screenshot: false, system_actions: false, memory_writes: false,
        api_keys_set: ({ openai_api: false, gemini_api: false, custom: false })
    })
    property var aiOauth: ({ connected: false, email: "", plan: "" })
    property var aiModels: ({})
    property var aiSession: ({ id: "", title: "New Chat" })
    property var aiSessions: []
    property var aiHistory: []
    property var aiMemories: []
    property bool aiBusy: false
    property bool oauthBusy: false
    property string liveStatus: ""
    property var pendingConfirmation: null

    // Toast notification banner
    property string toastText: ""
    property bool toastError: false
    property int toastSeq: 0

    signal openFilePickerRequested()
    signal openFolderPickerRequested()
    signal aiHistoryUpdated()

    function _readLocalFile(path) {
        try {
            const xhr = new XMLHttpRequest();
            xhr.open("GET", "file://" + path, false);
            xhr.send();
            if (xhr.status === 200 || xhr.status === 0) {
                return String(xhr.responseText || "").trim();
            }
        } catch (e) {}
        return "";
    }

    function initFromArgs() {
        const args = Qt.application.arguments || [];
        let tokenFile = "";
        for (let i = 0; i < args.length; i++) {
            const a = String(args[i]);
            if (a.startsWith("--url=")) baseUrl = a.slice(6);
            else if (a.startsWith("--token-file=")) tokenFile = a.slice(13);
            else if (a.startsWith("--token=")) token = a.slice(8);
            else if (a.startsWith("--icon=")) iconPath = a.slice(7);
            else if (a.startsWith("--page=")) initialPage = a.slice(7);
            else if (a.startsWith("--version=")) appVersion = a.slice(10);
            else if (a.startsWith("--language=")) I18n.language = a.slice(11);
            else if (a === "--send-file") openSendFileOnStart = true;
        }
        if (tokenFile && !token) {
            token = _readLocalFile(tokenFile);
        }
    }

    function showToast(msg, isErr) {
        if (!msg) return;
        toastText = String(msg);
        toastError = Boolean(isErr);
        toastSeq += 1;
    }

    // A chat is called "New Chat" in the files until it has a title.
    function chatTitle(title) {
        return title && title !== "New Chat" ? title : I18n.tr("New chat");
    }

    function clipboardMediaUrl(mediaId) {
        if (!baseUrl || !mediaId) return "";
        return baseUrl + "/api/clipboard/media?id=" + encodeURIComponent(String(mediaId)) + "&token=" + encodeURIComponent(token);
    }

    function request(method, path, body, cb) {
        if (!baseUrl) return;
        const xhr = new XMLHttpRequest();
        xhr.open(method, baseUrl + path);
        xhr.setRequestHeader("X-HyprLink-UI-Token", token);
        if (body !== null && body !== undefined) {
            xhr.setRequestHeader("Content-Type", "application/json; charset=utf-8");
        }
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) return;
            let data = null;
            try {
                data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
            } catch (e) {
                data = { ok: false, error: I18n.tr("Unexpected response") };
            }
            if (cb) cb(xhr.status, data);
        };
        xhr.send(body !== null && body !== undefined ? JSON.stringify(body) : null);
    }

    function refreshTheme() {
        request("GET", "/api/theme", null, function(code, data) {
            if (code === 200 && data && data.theme) {
                Theme.apply(data.theme);
            }
        });
    }

    // Replaces a value only when it changed, so lists keep their rows (hover, focus, scroll position).
    function _update(name, value) {
        if (JSON.stringify(api[name]) !== JSON.stringify(value)) api[name] = value;
    }

    function refreshState(full) {
        request("GET", "/api/state?full=" + (full ? "1" : "0"), null, function(code, data) {
            if (code !== 200 || !data || !data.ok) return;
            _update("daemon", data.daemon || daemon);
            _update("about", data.about || about);
            _update("phone", data.phone || phone);
            _update("notifications", data.notifications || []);
            _update("pendingPairs", data.pending_pairs || []);
            _update("pairingSession", data.pairing_session || null);
            if (data.pending_confirmation !== undefined) _update("pendingConfirmation", data.pending_confirmation || null);
            if (data.remote_ai_busy) aiBusy = true;
            _update("devices", data.devices || []);
            _update("clipboard", data.clipboard || []);
            _update("settings", data.settings || settings);
            I18n.language = settings.language_active || I18n.language;
            _update("update", data.update || update);
            _update("appCompat", data.app_compat || []);
            if (settings.ai_enabled !== undefined) {
                aiEnabled = Boolean(settings.ai_enabled);
            }
        });
    }

    function _applyAiPayload(data) {
        if (!data || !data.ok) return;
        if (data.ai_enabled !== undefined) aiEnabled = Boolean(data.ai_enabled);
        if (data.config) aiConfig = data.config;
        if (data.oauth) aiOauth = data.oauth;
        if (data.models) aiModels = data.models;
        if (data.session) aiSession = data.session;
        if (data.sessions) _update("aiSessions", data.sessions);
        if (data.history) {
            _update("aiHistory", data.history);
            aiHistoryUpdated();
        }
        if (data.memories) _update("aiMemories", data.memories);
        aiBusy = Boolean(data.busy);
        oauthBusy = Boolean(data.oauth_busy);
        liveStatus = data.live_status || "";
        _update("pendingConfirmation", data.pending_confirmation || null);
    }

    function refreshAi(fetchModels) {
        request("GET", "/api/ai/state?fetch_models=" + (fetchModels ? "1" : "0"), null, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
            }
        });
    }

    function pollAiLive() {
        if (!aiBusy && !oauthBusy && pendingConfirmation === null) return;
        request("GET", "/api/ai/live", null, function(code, data) {
            if (code !== 200 || !data) return;
            const wasBusy = aiBusy;
            const wasOauth = oauthBusy;
            aiBusy = Boolean(data.busy);
            oauthBusy = Boolean(data.oauth_busy);
            liveStatus = data.live_status || "";
            _update("pendingConfirmation", data.pending_confirmation || null);
            if (data.history && Array.isArray(data.history)) {
                _update("aiHistory", data.history);
                aiHistoryUpdated();
            }
            if ((wasBusy && !aiBusy) || (wasOauth && !oauthBusy)) {
                refreshAi(false);
                if (wasOauth && !oauthBusy && data.oauth_result) {
                    showToast(data.oauth_result.ok ? I18n.tr("Signed in to OpenAI") : (data.oauth_result.error || I18n.tr("Sign-in failed")), !data.oauth_result.ok);
                }
            }
        });
    }

    // Only ever opens the GitHub pages the update check builds from a validated version.
    function openUpdatePage(part) {
        const url = String((part || update).url || "");
        if (url.indexOf("https://github.com/huhncares-cmd/") === 0) Qt.openUrlExternally(url);
    }

    function runAction(actionName, extra, cb) {
        const payload = Object.assign({ action: actionName }, extra || {});
        request("POST", "/api/action", payload, function(code, data) {
            if (data && data.message) showToast(data.message, !data.ok);
            const needFull = (actionName === "adb_pair" || actionName === "scrcpy" || actionName === "scrcpy_app");
            refreshState(needFull);
            if (actionName === "set_ai_enabled" || actionName === "set_module" || actionName === "reset_modules") refreshAi(false);
            if (actionName === "set_theme_sync") refreshTheme();
            if (cb) cb(data);
        });
    }

    function discoverAdbPairing(cb) {
        adbDiscovering = true;
        request("GET", "/api/adb/discover", null, function(code, data) {
            adbDiscovering = false;
            if (code === 200 && data && Array.isArray(data.services)) {
                adbPairingServices = data.services;
            }
            if (cb) cb(adbPairingServices);
        });
    }

    function sendAiMessage(text) {
        const clean = String(text || "").trim();
        if (!clean || aiBusy) return;
        // Optimistic user bubble
        const next = aiHistory.slice();
        next.push({ role: "user", text: clean, timestamp: Qt.formatTime(new Date(), "hh:mm"), actions: [], steps: [] });
        aiHistory = next;
        aiBusy = true;
        liveStatus = I18n.tr("Sending…");
        aiHistoryUpdated();

        request("POST", "/api/ai/send", { text: clean, session_id: aiSession.id || "" }, function(code, data) {
            if (code !== 200 || !data || !data.ok) {
                aiBusy = false;
                liveStatus = "";
                showToast((data && data.error) || I18n.tr("Couldn't send the message"), true);
                refreshAi(false);
            }
        });
    }

    function aiSessionAction(action, id, title) {
        request("POST", "/api/ai/session", { action: action, id: id || "", title: title || "" }, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
                if (action === "delete") showToast(I18n.tr("Chat deleted"), false);
                else if (action === "rename") showToast(I18n.tr("Chat renamed"), false);
            }
        });
    }

    function confirmAiCommand(id, sha256, approved) {
        request("POST", "/api/ai/confirm", { id: id, sha256: sha256, approved: Boolean(approved) }, function(code, data) {
            if (code === 200 && data && data.ok) {
                pendingConfirmation = null;
                showToast(approved ? I18n.tr("Command approved") : I18n.tr("Command denied"), false);
            } else {
                showToast((data && data.error) || I18n.tr("Couldn't confirm the command"), true);
            }
        });
    }

    function saveAiConfig(patch, toastMsg) {
        request("POST", "/api/ai/config", patch || {}, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
                if (toastMsg) showToast(toastMsg, false);
            } else {
                showToast((data && data.error) || I18n.tr("Couldn't save the settings"), true);
            }
        });
    }

    function refreshAiModels() {
        showToast(I18n.tr("Refreshing list…"), false);
        request("POST", "/api/ai/models", {}, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
                showToast(I18n.tr("List updated"), false);
            }
        });
    }

    function startOpenAiOAuth() {
        oauthBusy = true;
        showToast(I18n.tr("Opening your browser…"), false);
        request("POST", "/api/ai/oauth", {}, function(code, data) {
            if (code !== 200 || !data || !data.ok) {
                oauthBusy = false;
                showToast((data && data.error) || I18n.tr("Couldn't start the sign-in"), true);
            }
        });
    }

    function saveMemory(title, content, filename) {
        request("POST", "/api/ai/memory", { action: "save", title: title, content: content, filename: filename || "" }, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
                showToast(I18n.tr("Note saved"), false);
            } else {
                showToast((data && data.error) || I18n.tr("Couldn't save the note"), true);
            }
        });
    }

    function deleteMemory(filename) {
        request("POST", "/api/ai/memory", { action: "delete", filename: filename }, function(code, data) {
            if (code === 200 && data && data.ok) {
                _applyAiPayload(data);
                showToast(I18n.tr("Note deleted"), false);
            }
        });
    }
}
