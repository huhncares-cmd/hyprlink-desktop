import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Page {
    id: root
    title: "Settings"

    property string moduleTab: "control"
    property bool ownAddress: false
    readonly property var settings: Api.settings
    readonly property bool strict: Boolean(settings.strict_vault)
    readonly property string host: settings.bind_host || "0.0.0.0"
    readonly property var shell: Api.update.shell || ({})

    readonly property var modules: ({
        control: [
            { id: "trackpad", icon: "touch_app", title: "Trackpad", hint: "Move the pointer, click and scroll" },
            { id: "keyboard", icon: "keyboard", title: "Keyboard", hint: "Type text and press shortcuts" },
            { id: "macropad", icon: "apps", title: "Macros", hint: "Shortcuts that fit the open window" },
            { id: "workspaces", icon: "view_carousel", title: "Workspaces", hint: "Switch between Hyprland workspaces" },
            { id: "media", icon: "music_note", title: "Sound and screen", hint: "Volume, brightness and the player" }
        ],
        files: [
            { id: "clipboard", icon: "content_paste", title: "Clipboard", hint: "Share copied text, pictures and files" },
            { id: "files", icon: "folder", title: "Files", hint: "Send, receive and browse your home folder" }
        ],
        pc: [
            { id: "terminal", icon: "terminal", title: "Terminal", hint: "A full shell on this PC" },
            { id: "screen", icon: "monitor", title: "Live view", hint: "See this PC's screen on the phone" },
            { id: "windows", icon: "filter_none", title: "Windows and system", hint: "Open windows, processes and load" },
            { id: "quick_actions", icon: "bolt", title: "Quick actions", hint: "Lock, sleep, theme and similar" },
            { id: "scrcpy", icon: "screen_share", title: "Phone screen", hint: "See and use the phone on this PC" },
            { id: "notifications", icon: "notifications", title: "Notifications", hint: "Show the phone's notifications here" }
        ],
        assistant: [
            { id: "ai", icon: "chat_bubble", title: "Assistant", hint: "Chat on the PC and the phone" }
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
        const found = [];
        if (u.available) found.push("HyprLink " + u.latest);
        if (shell.available) found.push("dotfiles " + shell.latest);
        if (found.length) return found.join(" and ") + (found.length > 1 ? " are out." : shell.available ? " are out." : " is out.");
        if (u.error) return "GitHub did not answer the last time.";
        return u.checked_at ? "HyprLink " + (u.current || Api.appVersion) + (shell.current ? " and dotfiles " + shell.current + " are" : " is") + " the newest." : "Not checked yet.";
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
    Heading { title: "Connection" }
    Group {
        ListItem {
            icon: Api.daemon.running ? "phonelink" : "link_off"
            title: Api.daemon.running ? "HyprLink is on" : "HyprLink is off"
            subtitle: Api.daemon.running
                ? (Api.daemon.ips && Api.daemon.ips.length ? Api.daemon.ips[0] + ", port " : "Port ") + Api.daemon.port
                : "Your phone cannot reach this PC."
            IconButton { visible: Api.daemon.running; icon: "restart_alt"; tonal: true; hint: "Restart"; onClicked: Api.runAction("daemon_restart") }
            Toggle { checked: Api.daemon.running; onToggled: (value) => Api.runAction(value ? "daemon_start" : "daemon_stop") }
        }
        Switch {
            icon: "wifi_tethering"
            title: "Let phones find this PC"
            subtitle: "Announces the PC in the local network. Without it, enter the address on the phone."
            on: root.settings.discovery !== false
            onSwitched: (value) => Api.runAction("set_discovery", { enabled: value })
        }
        ListItem {
            icon: "lan"
            title: "Reachable from"
            subtitle: root.host === "0.0.0.0" ? "Every network this PC is in" : root.host === "127.0.0.1" ? "Only this PC itself" : root.host
        }
        GroupBox {
            Segmented {
                base: Theme.containerHigh
                current: root.ownAddress ? "own" : root.host === "0.0.0.0" ? "0.0.0.0" : root.host === "127.0.0.1" ? "127.0.0.1" : "own"
                options: [{ value: "0.0.0.0", label: "Every network" }, { value: "127.0.0.1", label: "This PC only" }, { value: "own", label: "One address" }]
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
                text: "This includes public Wi-Fi. Only paired phones get in, but one address of your home network or VPN is safer."
            }
            Flow {
                visible: (root.settings.bind_exposure || "all") === "all" && (root.settings.bind_candidates || []).length > 0 || root.ownAddress
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: root.settings.bind_candidates || []
                    delegate: OptionChip {
                        required property var modelData
                        readonly property string kind: ({ tailscale: "Tailscale", vpn: "VPN", lan: "Home network" })[modelData.kind] || modelData.iface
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
                Button { text: "Use"; primary: true; implicitHeight: 46; onClicked: root.setHost(hostField.text) }
            }
        }
        Switch {
            icon: "push_pin"
            title: "Icon in the system tray"
            subtitle: "Not needed if your bar already has HyprLink."
            on: Boolean(root.settings.tray_icon)
            onSwitched: (value) => Api.runAction("set_tray", { enabled: value })
        }
    }

    // ---- features ---------------------------------------------------------------------
    Heading {
        Layout.topMargin: 20
        title: "What the phone may do"
        IconButton { icon: "replay"; size: 34; hint: "Back to the defaults"; onClicked: Api.runAction("reset_modules") }
    }
    UiText {
        Layout.fillWidth: true
        Layout.leftMargin: 8
        Layout.bottomMargin: 4
        wrapMode: Text.WordWrap
        muted: true
        size: 14
        text: root.strict ? "Everything asks for your fingerprint on the phone first." : "With the lock closed, the phone asks for your fingerprint before it opens that part."
    }
    Segmented {
        base: Theme.container
        current: root.moduleTab
        options: [{ value: "control", label: "Control" }, { value: "files", label: "Files" }, { value: "pc", label: "PC" }, { value: "assistant", label: "Assistant" }]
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
                    hint: module.locked ? "Asks for your fingerprint" : "Opens without fingerprint"
                    onClicked: Api.runAction("set_module_vault", { module: module.modelData.id, required: !module.locked })
                }
            }
        }
    }

    // ---- security ------------------------------------------------------------------------
    Heading { Layout.topMargin: 20; title: "Security" }
    Group {
        Switch {
            icon: "shield"
            title: "Fingerprint for everything"
            subtitle: "Every part of HyprLink stays locked until you confirm on the phone."
            on: root.strict
            onSwitched: (value) => Api.runAction("set_strict_vault", { enabled: value })
        }
        ListItem {
            icon: "timer"
            title: "Lock again after"
            Segmented {
                Layout.fillWidth: false
                Layout.preferredWidth: 220
                segmentHeight: 40
                base: Theme.containerHigh
                current: Number(root.settings.vault_ttl || 1800)
                options: [{ value: 900, label: "15 min" }, { value: 1800, label: "30 min" }, { value: 3600, label: "1 hour" }]
                onPicked: (value) => Api.runAction("set_vault_ttl", { seconds: value })
            }
        }
        ListItem {
            icon: "lock"
            title: "Lock all phones now"
            subtitle: "They have to confirm with the fingerprint again."
            Button { text: "Lock"; onClicked: Api.runAction("lock_vault") }
        }
        GroupBox {
            UiText { Layout.fillWidth: true; text: "What the assistant may use" }
            AssistantRights { Layout.fillWidth: true; base: Theme.containerHigh }
            UiText { Layout.fillWidth: true; text: "Every command still needs your approval."; muted: true; small: true; wrapMode: Text.WordWrap }
        }
        Switch {
            icon: "visibility_off"
            title: "Show notifications marked as private"
            subtitle: "Some banking and login apps ask Android to keep their notifications on the phone."
            on: Boolean(root.settings.allow_local_only_notifications)
            onSwitched: (value) => Api.runAction("set_allow_local_only_notifications", { enabled: value })
        }
    }

    // ---- appearance and system ---------------------------------------------------------------
    Heading { Layout.topMargin: 20; title: "This PC" }
    Group {
        Switch {
            icon: "palette"
            title: "Colours from your desktop"
            subtitle: root.settings.theme_sync ? "Now from: " + Theme.source : "HyprLink uses its own colours."
            on: Boolean(root.settings.theme_sync)
            onSwitched: (value) => Api.runAction("set_theme_sync", { enabled: value })
        }
        ListItem {
            icon: "folder"
            title: "Received files"
            subtitle: root.settings.shared_dir || "~/Downloads/HyprLink"
            Button { text: "Open"; onClicked: Api.runAction("open_shared_dir") }
            Button { text: "Change"; onClicked: Api.openFolderPickerRequested() }
        }
        ListItem {
            icon: "mouse"
            title: "Acts as mouse and keyboard"
            subtitle: root.settings.uinput_ready ? "Allowed" : "Needed for the trackpad, the keyboard and macros"
            Button { visible: !root.settings.uinput_ready; text: "Allow"; primary: true; onClicked: Api.runAction("setup_uinput") }
        }
        ListItem {
            icon: "tune"
            title: "Hyprland config"
            subtitle: "Which kind of config file you use"
            Segmented {
                Layout.fillWidth: false
                Layout.preferredWidth: 250
                segmentHeight: 40
                base: Theme.containerHigh
                current: root.settings.hyprland_mode || "auto"
                options: [{ value: "auto", label: "Detect" }, { value: "lua", label: "Lua" }, { value: "classic", label: "Classic" }]
                onPicked: (value) => Api.runAction("set_hyprland_mode", { mode: value })
            }
        }
        Switch {
            icon: "system_update"
            title: "Check for updates automatically"
            subtitle: "Asks GitHub once a day for a new release" + (root.shell.current ? " of HyprLink and your dotfiles" : "") + ". Sends nothing about you and installs nothing."
            on: root.settings.update_check !== false
            onSwitched: (value) => Api.runAction("set_update_check", { enabled: value })
        }
        ListItem {
            icon: "restart_alt"
            title: "Updates"
            subtitle: root.updateText()
            subtitleLines: 2
            Button { visible: Api.update.available === true; text: "View"; primary: true; onClicked: Api.openUpdatePage() }
            Button { visible: root.shell.available === true; text: Api.update.available ? "View dotfiles" : "View"; primary: true; onClicked: Api.openUpdatePage(root.shell) }
            Button { text: "Check now"; busy: Api.update.checking === true; enabled: !busy; onClicked: Api.runAction("update_check_now") }
        }
        ListItem {
            icon: "info"
            title: "About HyprLink"
            subtitle: "Version " + (Api.about.version || Api.appVersion)
            interactive: true
            onClicked: aboutDialog.open()
            Icon { Layout.rightMargin: 8; icon: "chevron_right"; size: 22 }
        }
    }

    Dialog {
        id: aboutDialog
        title: "HyprLink " + (Api.about.version || Api.appVersion)

        readonly property var facts: [
            ["Build", Api.about.build_tag],
            ["Pairing protocol", "Version " + (Api.about.auth_protocol || 2)],
            ["Licence", Api.about.license],
            ["Made by", Api.about.author],
            ["This PC", (Api.about.hostname || "") + (Api.about.python_version ? ", Python " + Api.about.python_version : "")],
            ["Certificate", Api.daemon.fingerprint],
            ["Config file", Api.about.config_path],
            ["Fonts", "Google Sans Flex, Material Icons"]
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
                text: "Copy"
                icon: "content_copy"
                onClicked: Api.runAction("copy_text", { text: ["HyprLink " + (Api.about.version || Api.appVersion)].concat(aboutDialog.facts.map(fact => fact[0] + ": " + fact[1])).join("\n") })
            }
            Button { text: "GitHub"; icon: "open_in_new"; onClicked: Qt.openUrlExternally(Api.about.repo_url || "https://github.com/huhncares-cmd/hyprlink-desktop") }
            Item { Layout.fillWidth: true }
            Button { text: "Close"; primary: true; onClicked: aboutDialog.close() }
        }
    }
}
