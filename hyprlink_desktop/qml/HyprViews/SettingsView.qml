import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Page {
    id: root
    title: I18n.tr("Settings")

    property string moduleTab: "control"
    property bool ownAddress: false
    readonly property var settings: Api.settings
    readonly property bool strict: Boolean(settings.strict_vault)
    readonly property string host: settings.bind_host || "0.0.0.0"
    readonly property var shell: Api.update.shell || ({})

    readonly property var modules: ({
        control: [
            { id: "trackpad", icon: "touch_app", title: I18n.tr("Trackpad"), hint: I18n.tr("Move the pointer, click and scroll") },
            { id: "keyboard", icon: "keyboard", title: I18n.tr("Keyboard"), hint: I18n.tr("Type text and use shortcuts") },
            { id: "macropad", icon: "apps", title: I18n.tr("Macros"), hint: I18n.tr("One-tap shortcuts for the active app") },
            { id: "workspaces", icon: "view_carousel", title: I18n.tr("Workspaces"), hint: I18n.tr("Switch between workspaces") },
            { id: "media", icon: "music_note", title: I18n.tr("Sound and display"), hint: I18n.tr("Volume, brightness and media player") }
        ],
        files: [
            { id: "clipboard", icon: "content_paste", title: I18n.tr("Clipboard"), hint: I18n.tr("Copy on one device, paste on the other") },
            { id: "files", icon: "folder", title: I18n.tr("Files"), hint: I18n.tr("Send, receive and browse files in your home folder") }
        ],
        pc: [
            { id: "terminal", icon: "terminal", title: I18n.tr("Terminal"), hint: I18n.tr("Run commands on this PC") },
            { id: "screen", icon: "monitor", title: I18n.tr("Live view"), hint: I18n.tr("View and control this PC's screen") },
            { id: "windows", icon: "filter_none", title: I18n.tr("Windows and system"), hint: I18n.tr("Open windows, running programs and memory") },
            { id: "quick_actions", icon: "bolt", title: I18n.tr("Quick actions"), hint: I18n.tr("Lock the PC, turn off the screen and more") },
            { id: "scrcpy", icon: "screen_share", title: I18n.tr("Phone screen"), hint: I18n.tr("View and control the phone on this PC") },
            { id: "notifications", icon: "notifications", title: I18n.tr("Notifications"), hint: I18n.tr("Show phone notifications on this PC") }
        ],
        assistant: [
            { id: "ai", icon: "chat_bubble", title: I18n.tr("Assistant"), hint: I18n.tr("Chat with an AI model, here and on your phone") }
        ]
    })

    function moduleOn(id) {
        const all = settings.modules;
        if (all && all[id] !== undefined) return Boolean(all[id]);
        return id === "ai" ? Api.aiEnabled : true;
    }
    function moduleLocked(id) {
        if (strict) return true;
        const rules = settings.vault_modules;
        if (rules && rules[id] !== undefined) return Boolean(rules[id]);
        return ["files", "terminal", "screen", "ai"].indexOf(id) >= 0;
    }
    function updateText() {
        const u = Api.update;
        const versions = { version: u.available ? u.latest : u.current || Api.appVersion, dotfiles: shell.available ? shell.latest : shell.current };
        if (u.available && shell.available) return I18n.tr("HyprLink {version} and dotfiles {dotfiles} are available", versions);
        if (u.available) return I18n.tr("HyprLink {version} is available", versions);
        if (shell.available) return I18n.tr("Dotfiles {version} are available", { version: shell.latest });
        if (u.error) return I18n.tr("GitHub was unreachable during the last check");
        if (!u.checked_at) return I18n.tr("Not checked yet");
        return shell.current ? I18n.tr("HyprLink {version} and dotfiles {dotfiles} are up to date", versions) : I18n.tr("HyprLink {version} is up to date", versions);
    }
    function setHost(value) {
        ownAddress = false;
        Api.runAction("set_bind_host", { host: value });
    }

    // Row with a switch
    component Switch: ListItem {
        id: row
        property bool on: false
        default property alias extras: extraRow.data
        signal switched(bool value)
        interactive: true
        subtitleLines: 3
        onClicked: switched(!on)
        trailing: [
            RowLayout { id: extraRow },
            Toggle { checked: row.on; onToggled: (value) => row.switched(value) }
        ]
    }

    // ---- connection -----------------------------------------------------------------
    Heading { title: I18n.tr("Connection") }
    Group {
        ListItem {
            icon: Api.daemon.running ? "phonelink" : "link_off"
            title: Api.daemon.running ? I18n.tr("HyprLink is on") : I18n.tr("HyprLink is off")
            subtitle: Api.daemon.running
                ? (Api.daemon.ips && Api.daemon.ips.length ? I18n.tr("{address}, port {port}", { address: Api.daemon.ips[0], port: Api.daemon.port }) : I18n.tr("Port {port}", { port: Api.daemon.port }))
                : I18n.tr("Your phone can't connect to this PC")
            IconButton { visible: Api.daemon.running; icon: "restart_alt"; tonal: true; hint: I18n.tr("Restart"); onClicked: Api.runAction("daemon_restart") }
            Toggle { checked: Api.daemon.running; onToggled: (value) => Api.runAction(value ? "daemon_start" : "daemon_stop") }
        }
        Switch {
            icon: "wifi_tethering"
            title: I18n.tr("Visible on the network")
            subtitle: I18n.tr("If turned off, you need to enter this PC's address on your phone")
            on: root.settings.discovery !== false
            onSwitched: (value) => Api.runAction("set_discovery", { enabled: value })
        }
        ListItem {
            icon: "lan"
            title: I18n.tr("Allow connections from")
            subtitle: root.host === "0.0.0.0" ? I18n.tr("All networks this PC is connected to") : root.host === "127.0.0.1" ? I18n.tr("This PC only") : root.host
        }
        GroupBox {
            Segmented {
                base: Theme.containerHigh
                current: root.ownAddress ? "own" : root.host === "0.0.0.0" ? "0.0.0.0" : root.host === "127.0.0.1" ? "127.0.0.1" : "own"
                options: [{ value: "0.0.0.0", label: I18n.tr("All networks") }, { value: "127.0.0.1", label: I18n.tr("This PC only") }, { value: "own", label: I18n.tr("One network") }]
                onPicked: (value) => {
                    if (value !== "own") { root.setHost(value); return; }
                    root.ownAddress = true;
                    hostField.text = root.host === "0.0.0.0" || root.host === "127.0.0.1" ? "" : root.host;
                }
            }
            UiText {
                visible: (root.settings.bind_exposure || "all") === "all"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                muted: true
                size: 14
                text: I18n.tr("This includes public Wi-Fi. Only paired phones can connect, but limiting it to your home network or VPN is safer.")
            }
            Flow {
                visible: (root.settings.bind_exposure || "all") === "all" && (root.settings.bind_candidates || []).length > 0 || root.ownAddress
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: root.settings.bind_candidates || []
                    delegate: OptionChip {
                        required property var modelData
                        readonly property string kind: ({ tailscale: "Tailscale", vpn: "VPN", lan: I18n.tr("Home network") })[modelData.kind] || modelData.iface
                        label: kind + ", " + modelData.ip
                        on: root.host === modelData.ip
                        onToggled: root.setHost(modelData.ip)
                    }
                }
            }
            RowLayout {
                visible: root.ownAddress
                Layout.fillWidth: true
                spacing: 8
                TextField { id: hostField; Layout.fillWidth: true; mono: true; placeholder: "192.168.1.20"; onAccepted: root.setHost(text) }
                Button { text: I18n.tr("Apply"); primary: true; implicitHeight: 46; onClicked: root.setHost(hostField.text) }
            }
        }
        Switch {
            icon: "push_pin"
            title: I18n.tr("System tray icon")
            subtitle: I18n.tr("Opens HyprLink from your panel")
            on: Boolean(root.settings.tray_icon)
            onSwitched: (value) => Api.runAction("set_tray", { enabled: value })
        }
    }

    // ---- features ---------------------------------------------------------------------
    Heading {
        Layout.topMargin: 20
        title: I18n.tr("Phone permissions")
        IconButton { icon: "replay"; size: 34; hint: I18n.tr("Restore defaults"); onClicked: Api.runAction("reset_modules") }
    }
    UiText {
        Layout.fillWidth: true
        Layout.leftMargin: 8
        Layout.bottomMargin: 4
        wrapMode: Text.WordWrap
        muted: true
        size: 14
        text: root.strict ? I18n.tr("Every feature requires your fingerprint on the phone.") : I18n.tr("Turn features on or off. A closed lock means the phone asks for your fingerprint first.")
    }
    Segmented {
        base: Theme.container
        current: root.moduleTab
        options: [{ value: "control", label: I18n.tr("Control") }, { value: "files", label: I18n.tr("Files") }, { value: "pc", label: I18n.tr("PC") }, { value: "assistant", label: I18n.tr("Assistant") }]
        onPicked: (value) => root.moduleTab = value
    }
    Group {
        Repeater {
            model: root.modules[root.moduleTab]
            delegate: Switch {
                id: module
                required property var modelData
                readonly property bool locked: root.moduleLocked(modelData.id)
                icon: modelData.icon
                title: modelData.title
                subtitle: modelData.hint
                on: root.moduleOn(modelData.id)
                onSwitched: (value) => Api.runAction("set_module", { module: modelData.id, enabled: value })
                IconButton {
                    icon: module.locked ? "lock" : "lock_open"
                    tonal: module.locked
                    enabled: module.on && !root.strict
                    hint: module.locked ? I18n.tr("Fingerprint required") : I18n.tr("No fingerprint required")
                    onClicked: Api.runAction("set_module_vault", { module: module.modelData.id, required: !module.locked })
                }
            }
        }
    }

    // ---- security ------------------------------------------------------------------------
    Heading { Layout.topMargin: 20; title: I18n.tr("Security") }
    Group {
        Switch {
            icon: "shield"
            title: I18n.tr("Always require fingerprint")
            subtitle: I18n.tr("Applies to every feature")
            on: root.strict
            onSwitched: (value) => Api.runAction("set_strict_vault", { enabled: value })
        }
        ListItem {
            icon: "timer"
            title: I18n.tr("Lock again after")
            Segmented {
                Layout.fillWidth: false
                Layout.preferredWidth: 220
                segmentHeight: 40
                base: Theme.containerHigh
                current: Number(root.settings.vault_ttl || 1800)
                options: [{ value: 900, label: I18n.tr("15 min") }, { value: 1800, label: I18n.tr("30 min") }, { value: 3600, label: I18n.tr("1 hour") }]
                onPicked: (value) => Api.runAction("set_vault_ttl", { seconds: value })
            }
        }
        ListItem {
            icon: "lock"
            title: I18n.tr("Lock all phones")
            subtitle: I18n.tr("Your fingerprint is required the next time")
            Button { text: I18n.tr("Lock"); onClicked: Api.runAction("lock_vault") }
        }
        GroupBox {
            UiText { Layout.fillWidth: true; text: I18n.tr("Assistant access") }
            AssistantRights { Layout.fillWidth: true; base: Theme.containerHigh }
            UiText { Layout.fillWidth: true; text: I18n.tr("Commands always need your approval."); muted: true; small: true; wrapMode: Text.WordWrap }
        }
        Switch {
            icon: "visibility_off"
            title: I18n.tr("Show private notifications")
            subtitle: I18n.tr("Some apps, such as banking apps, keep these on the phone")
            on: Boolean(root.settings.allow_local_only_notifications)
            onSwitched: (value) => Api.runAction("set_allow_local_only_notifications", { enabled: value })
        }
    }

    // ---- appearance and system ---------------------------------------------------------------
    Heading { Layout.topMargin: 20; title: I18n.tr("This PC") }
    Group {
        Switch {
            icon: "palette"
            title: I18n.tr("Match desktop colours")
            subtitle: root.settings.theme_sync ? I18n.tr("Current source: {name}", { name: I18n.tr(Theme.source) }) : I18n.tr("HyprLink uses its own colours")
            on: Boolean(root.settings.theme_sync)
            onSwitched: (value) => Api.runAction("set_theme_sync", { enabled: value })
        }
        ListItem {
            icon: "folder"
            title: I18n.tr("Received files")
            subtitle: root.settings.shared_dir || "~/Downloads/HyprLink"
            Button { text: I18n.tr("Open"); onClicked: Api.runAction("open_shared_dir") }
            Button { text: I18n.tr("Change"); onClicked: Api.openFolderPickerRequested() }
        }
        ListItem {
            icon: "mouse"
            title: I18n.tr("Mouse and keyboard control")
            subtitle: root.settings.uinput_ready ? I18n.tr("Allowed") : I18n.tr("Required for trackpad, keyboard and macros")
            Button { visible: !root.settings.uinput_ready; text: I18n.tr("Allow"); primary: true; onClicked: Api.runAction("setup_uinput") }
        }
        ListItem {
            icon: "tune"
            title: I18n.tr("Hyprland configuration")
            subtitle: I18n.tr("If unsure, leave this on Detect")
            Segmented {
                Layout.fillWidth: false
                Layout.preferredWidth: 250
                segmentHeight: 40
                base: Theme.containerHigh
                current: root.settings.hyprland_mode || "auto"
                options: [{ value: "auto", label: I18n.tr("Detect") }, { value: "lua", label: I18n.tr("Lua") }, { value: "classic", label: I18n.tr("Classic") }]
                onPicked: (value) => Api.runAction("set_hyprland_mode", { mode: value })
            }
        }
        ListItem {
            icon: "language"
            title: I18n.tr("Language")
            subtitle: root.settings.language !== "auto" ? "" : root.settings.language_of_shell ? I18n.tr("Follows the settings of the shell") : I18n.tr("Follows the system language")
            Segmented {
                Layout.fillWidth: false
                Layout.preferredWidth: 264
                segmentHeight: 40
                base: Theme.containerHigh
                current: root.settings.language || "auto"
                // Languages keep their own names, so everybody finds theirs.
                options: [{ value: "auto", label: I18n.tr("Automatic") }, { value: "en", label: "English" }, { value: "de", label: "Deutsch" }]
                onPicked: (value) => Api.runAction("set_language", { language: value })
            }
        }
        Switch {
            icon: "system_update"
            title: I18n.tr("Check for updates automatically")
            subtitle: root.shell.current ? I18n.tr("Checks once a day for new versions of HyprLink and your dotfiles. Nothing is installed automatically.")
                : I18n.tr("Checks once a day for a new version. Nothing is installed automatically.")
            on: root.settings.update_check !== false
            onSwitched: (value) => Api.runAction("set_update_check", { enabled: value })
        }
        ListItem {
            icon: "restart_alt"
            title: I18n.tr("Updates")
            subtitle: root.updateText()
            subtitleLines: 2
            Button { visible: Api.update.available === true; text: I18n.tr("View"); primary: true; onClicked: Api.openUpdatePage() }
            Button { visible: root.shell.available === true; text: Api.update.available ? I18n.tr("View dotfiles") : I18n.tr("View"); primary: true; onClicked: Api.openUpdatePage(root.shell) }
            Button { text: I18n.tr("Check now"); busy: Api.update.checking === true; enabled: !busy; onClicked: Api.runAction("update_check_now") }
        }
        ListItem {
            icon: "info"
            title: I18n.tr("About HyprLink")
            subtitle: I18n.tr("Version {version}", { version: Api.about.version || Api.appVersion })
            interactive: true
            onClicked: aboutDialog.open()
            Icon { Layout.rightMargin: 8; icon: "chevron_right"; size: 22 }
        }
    }

    Dialog {
        id: aboutDialog
        title: "HyprLink " + (Api.about.version || Api.appVersion)

        readonly property var facts: [
            [I18n.tr("Build"), Api.about.build_tag],
            [I18n.tr("Pairing protocol"), I18n.tr("Version {version}", { version: Api.about.auth_protocol || 2 })],
            [I18n.tr("Licence"), Api.about.license],
            [I18n.tr("Developed by"), Api.about.author],
            [I18n.tr("This PC"), (Api.about.hostname || "") + (Api.about.python_version ? ", Python " + Api.about.python_version : "")],
            [I18n.tr("Certificate"), Api.daemon.fingerprint],
            [I18n.tr("Configuration file"), Api.about.config_path],
            [I18n.tr("Fonts"), "Google Sans Flex, Material Icons"]
        ].filter(fact => Boolean(fact[1]))

        Group {
            Repeater {
                model: aboutDialog.facts
                delegate: GroupBox {
                    id: fact
                    required property var modelData
                    padding: 12
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 6
                        Layout.rightMargin: 6
                        spacing: 16
                        UiText { text: fact.modelData[0]; muted: true; size: 14 }
                        UiText { Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; text: fact.modelData[1]; size: 14; elide: Text.ElideMiddle }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 4
            spacing: 8
            Button {
                text: I18n.tr("Copy")
                icon: "content_copy"
                onClicked: Api.runAction("copy_text", { text: ["HyprLink " + (Api.about.version || Api.appVersion)].concat(aboutDialog.facts.map(fact => fact[0] + ": " + fact[1])).join("\n") })
            }
            Button { text: "GitHub"; icon: "open_in_new"; onClicked: Qt.openUrlExternally(Api.about.repo_url || "https://github.com/huhncares-cmd/hyprlink-desktop") }
            Item { Layout.fillWidth: true }
            Button { text: I18n.tr("Close"); primary: true; onClicked: aboutDialog.close() }
        }
    }
}
