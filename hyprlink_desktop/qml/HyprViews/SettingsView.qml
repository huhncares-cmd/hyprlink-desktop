import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Flickable {
    id: root
    contentWidth: width
    contentHeight: sCol.implicitHeight + 40
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    property string moduleTab: "control"
    property bool customBindOpen: false

    readonly property var moduleCatalog: ({
        control: [
            { id: "trackpad",   icon: "󰟸", title: "Trackpad",        hint: "Touchpad & mouse" },
            { id: "keyboard",   icon: "󰌌", title: "Keyboard",        hint: "Text & shortcut keys" },
            { id: "macropad",   icon: "󰌧", title: "Macro Pad",       hint: "Context-aware macros" },
            { id: "workspaces", icon: "󰖲", title: "Workspaces",      hint: "Switch Hyprland WS" },
            { id: "media",      icon: "󰎆", title: "Media & Display", hint: "Volume, brightness, MPRIS" }
        ],
        files: [
            { id: "clipboard",  icon: "󰅍", title: "Clipboard Sync",  hint: "Text, images & files" },
            { id: "files",      icon: "󰉋", title: "Files & Browser", hint: "Send/receive & browse ~" }
        ],
        pc: [
            { id: "terminal",      icon: "󰆍", title: "Terminal (PTY)",  hint: "Interactive login shell" },
            { id: "screen",        icon: "󰍹", title: "Live Screen",     hint: "MJPEG stream & audio" },
            { id: "windows",       icon: "󰖯", title: "Windows & Sys",   hint: "Windows, procs & info" },
            { id: "quick_actions", icon: "󰉁", title: "Quick Actions",   hint: "Lock, monitors, theme" },
            { id: "scrcpy",        icon: "󰄜", title: "Phone Mirror",    hint: "Launch scrcpy on PC" },
            { id: "notifications", icon: "󰂚", title: "Notifications",   hint: "Mirror phone alerts" }
        ],
        assistant: [
            { id: "ai",            icon: "󰚩", title: "AI Assistant",    hint: "Desktop & phone chat" }
        ]
    })

    function modEnabled(id) {
        const mods = Api.settings.modules;
        if (mods && mods[id] !== undefined) return Boolean(mods[id]);
        return id === "ai" ? Boolean(Api.aiEnabled) : true;
    }

    function modVault(id) {
        if (Boolean(Api.settings.strict_vault)) return true;
        const vm = Api.settings.vault_modules;
        if (vm && vm[id] !== undefined) return Boolean(vm[id]);
        return id === "files" || id === "terminal" || id === "screen" || id === "ai";
    }

    function countEnabled() {
        const groups = ["control", "files", "pc", "assistant"];
        let active = 0, total = 0;
        for (let g = 0; g < groups.length; g++) {
            const items = moduleCatalog[groups[g]];
            for (let i = 0; i < items.length; i++) {
                total++;
                if (modEnabled(items[i].id)) active++;
            }
        }
        return active + " / " + total;
    }

    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    component SectionLabel: Text {
        Layout.fillWidth: true
        Layout.topMargin: 6
        Layout.leftMargin: 2
        font.family: Theme.fontSans
        font.pixelSize: 11
        font.weight: Font.DemiBold
        font.letterSpacing: 0.8
        color: Theme.textMuted
    }

    component RowDivider: Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.alpha(Theme.borderSubtle, 0.55)
    }

    ColumnLayout {
        id: sCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 22 }
        spacing: 8

        // ---- Page Header --------------------------------------------------
        Text {
            text: "Settings"
            font.family: Theme.fontSans
            font.pixelSize: 20
            font.weight: Font.DemiBold
            color: Theme.textPrimary
            Layout.bottomMargin: 4
        }

        // ---- SERVICE ------------------------------------------------------
        SectionLabel { text: "SERVICE" }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: svcCol.implicitHeight + 24

            ColumnLayout {
                id: svcCol
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16; topMargin: 12 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    Rectangle {
                        width: 9; height: 9; radius: 5
                        color: Api.daemon.running ? Theme.success : Theme.danger
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: Api.daemon.running ? "Daemon Running" : "Daemon Stopped"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Api.daemon.running
                                ? ("HTTPS :" + Api.daemon.port + (Api.daemon.ips && Api.daemon.ips.length ? "  ·  " + Api.daemon.ips[0] : "") + (Api.daemon.pid ? "  ·  PID " + Api.daemon.pid : ""))
                                : "Start the daemon so your phone can discover this PC"
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }

                    StudioButton {
                        visible: !Api.daemon.running
                        text: "Start"
                        icon: "󰐊"
                        primary: true
                        compact: true
                        onClicked: Api.runAction("daemon_start")
                    }
                    StudioButton {
                        visible: Api.daemon.running
                        text: "Restart"
                        icon: "󰑐"
                        compact: true
                        onClicked: Api.runAction("daemon_restart")
                    }
                    StudioButton {
                        visible: Api.daemon.running
                        text: "Stop"
                        icon: "󰓛"
                        danger: true
                        compact: true
                        onClicked: Api.runAction("daemon_stop")
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "System Tray Icon"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Disable when using a Quickshell bar with built-in HyprLink controls"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.tray_icon)
                        onToggled: (v) => Api.runAction("set_tray", { enabled: v })
                    }
                }
            }
        }

        // ---- MODULES (Compact, Category-Tabbed Per-Tile Control) ----------
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 8
            Text {
                Layout.leftMargin: 2
                text: "MODULES"
                font.family: Theme.fontSans
                font.pixelSize: 11
                font.weight: Font.DemiBold
                font.letterSpacing: 0.8
                color: Theme.textMuted
            }
            Text {
                text: "·  " + root.countEnabled() + " active"
                font.family: Theme.fontMono
                font.pixelSize: 11
                color: Theme.textMuted
            }
            Item { Layout.fillWidth: true }
            Text {
                text: Boolean(Api.settings.strict_vault) ? "All locked by Strict Vault" : "Toggle feature or 󰌾 Vault lock"
                font.family: Theme.fontSans
                font.pixelSize: 11
                color: Boolean(Api.settings.strict_vault) ? Theme.warning : Theme.textMuted
            }
        }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: modCol.implicitHeight + 24

            ColumnLayout {
                id: modCol
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16; topMargin: 12 }
                spacing: 12

                // Category filter strip + compact Reset button
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Repeater {
                        model: [
                            { id: "control",   label: "Control" },
                            { id: "files",     label: "Files" },
                            { id: "pc",        label: "PC & Bridge" },
                            { id: "assistant", label: "Assistant" }
                        ]
                        delegate: StudioChip {
                            required property var modelData
                            text: modelData.label
                            active: root.moduleTab === modelData.id
                            onClicked: root.moduleTab = modelData.id
                        }
                    }

                    Item { Layout.fillWidth: true }

                    StudioIconBtn {
                        icon: "󰑐"
                        size: 26
                        iconSize: 13
                        tooltip: "Reset modules to defaults"
                        onClicked: Api.runAction("reset_modules")
                    }
                }

                // 2-column compact tile toggle grid for the selected category
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 10
                    rowSpacing: 8

                    Repeater {
                        model: root.moduleCatalog[root.moduleTab] || []
                        delegate: Rectangle {
                            id: modTile
                            required property var modelData
                            readonly property bool isOn: root.modEnabled(modelData.id)
                            readonly property bool isVault: root.modVault(modelData.id)
                            readonly property bool strictOn: Boolean(Api.settings.strict_vault)

                            Layout.fillWidth: true
                            implicitHeight: 50
                            radius: Theme.radiusSm
                            color: isOn ? Theme.bgElevated : Theme.alpha(Theme.bgBase, 0.55)
                            border.width: 1
                            border.color: isOn ? Theme.alpha(Theme.borderSubtle, 0.9) : Theme.alpha(Theme.borderSubtle, 0.45)

                            RowLayout {
                                anchors { fill: parent; leftMargin: 11; rightMargin: 10 }
                                spacing: 10

                                Text {
                                    text: modTile.modelData.icon
                                    font.family: Theme.fontMono
                                    font.pixelSize: 15
                                    color: modTile.isOn ? Theme.accent : Theme.textMuted
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    Text {
                                        Layout.fillWidth: true
                                        text: modTile.modelData.title
                                        font.family: Theme.fontSans
                                        font.pixelSize: 12
                                        font.weight: Font.Medium
                                        color: modTile.isOn ? Theme.textPrimary : Theme.textMuted
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: modTile.modelData.hint
                                        font.family: Theme.fontSans
                                        font.pixelSize: 10
                                        color: Theme.textMuted
                                        elide: Text.ElideRight
                                    }
                                }

                                StudioIconBtn {
                                    icon: modTile.isVault ? "󰌾" : "󰿆"
                                    size: 26
                                    iconSize: 13
                                    active: modTile.isVault
                                    enabled: modTile.isOn && !modTile.strictOn
                                    opacity: modTile.isOn ? (modTile.strictOn ? 0.7 : 1.0) : 0.35
                                    tooltip: modTile.strictOn
                                        ? "Locked by Strict Vault"
                                        : (modTile.isVault ? "Biometric Vault required (click to unlock policy)" : "Regular device auth (click to require Vault)")
                                    onClicked: Api.runAction("set_module_vault", { module: modTile.modelData.id, required: !modTile.isVault })
                                }

                                StudioSwitch {
                                    checked: modTile.isOn
                                    onToggled: (v) => Api.runAction("set_module", { module: modTile.modelData.id, enabled: v })
                                }
                            }
                        }
                    }
                }
            }
        }

        // ---- SECURITY & NETWORK -------------------------------------------
        SectionLabel { text: "SECURITY & NETWORK" }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: secCol.implicitHeight + 24

            ColumnLayout {
                id: secCol
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16; topMargin: 12 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Strict Vault (Lock Everything)"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Global override — require biometric Vault Key for ALL HyprLink features without exception"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioButton {
                        text: "Lock All"
                        icon: "󰌾"
                        compact: true
                        onClicked: Api.runAction("lock_vault")
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.strict_vault)
                        onToggled: (v) => Api.runAction("set_strict_vault", { enabled: v })
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Vault Session Timeout"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Automatically re-lock Vault after maximum lifetime"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    RowLayout {
                        spacing: 5
                        StudioChip {
                            text: "15m"
                            active: Number(Api.settings.vault_ttl || 1800) === 900
                            onClicked: Api.runAction("set_vault_ttl", { seconds: 900 })
                        }
                        StudioChip {
                            text: "30m"
                            active: Number(Api.settings.vault_ttl || 1800) === 1800
                            onClicked: Api.runAction("set_vault_ttl", { seconds: 1800 })
                        }
                        StudioChip {
                            text: "1h"
                            active: Number(Api.settings.vault_ttl || 1800) === 3600
                            onClicked: Api.runAction("set_vault_ttl", { seconds: 3600 })
                        }
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "AI Permissions"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Desktop-authoritative — every AI shell command still requires explicit confirmation"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    RowLayout {
                        spacing: 5
                        StudioChip {
                            icon: "󰍹"
                            text: "Context"
                            active: Boolean(Api.aiConfig.screen_context)
                            onClicked: Api.saveAiConfig({ screen_context: !Api.aiConfig.screen_context }, "AI screen context updated")
                        }
                        StudioChip {
                            icon: "󰄄"
                            text: "Screen"
                            active: Boolean(Api.aiConfig.attach_screenshot)
                            onClicked: Api.saveAiConfig({ attach_screenshot: !Api.aiConfig.attach_screenshot }, "AI screenshot access updated")
                        }
                        StudioChip {
                            icon: "󰆍"
                            text: "Shell"
                            active: Boolean(Api.aiConfig.system_actions)
                            onClicked: Api.saveAiConfig({ system_actions: !Api.aiConfig.system_actions }, "AI system commands updated")
                        }
                        StudioChip {
                            icon: "󰍛"
                            text: "Memory"
                            active: Boolean(Api.aiConfig.memory_writes)
                            onClicked: Api.saveAiConfig({ memory_writes: !Api.aiConfig.memory_writes }, "AI memory writes updated")
                        }
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Allow Local-Only Phone Notifications"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Forward Android FLAG_LOCAL_ONLY alerts (blocked by default — includes some banking/2FA prompts)"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.allow_local_only_notifications)
                        onToggled: (v) => Api.runAction("set_allow_local_only_notifications", { enabled: v })
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "LAN Auto-Discovery (UDP)"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Advertise this PC via UDP broadcast on the configured listen interface"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioSwitch {
                        checked: Api.settings.discovery !== false
                        onToggled: (v) => Api.runAction("set_discovery", { enabled: v })
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Check for Updates"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Once a day, asks GitHub for the newest release tag (no identifiers sent, nothing installed)"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    StudioSwitch {
                        checked: Api.settings.update_check !== false
                        onToggled: (v) => Api.runAction("set_update_check", { enabled: v })
                    }
                }

                RowDivider {}

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text {
                                Layout.fillWidth: true
                                text: "Listen Address"
                                font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Current: " + (Api.settings.bind_host || "0.0.0.0") + "  ·  restrict to 127.0.0.1 or a VPN/Tailscale IP if desired"
                                font.family: Theme.fontMono; font.pixelSize: 11; color: Theme.textMuted
                                elide: Text.ElideRight
                            }
                        }
                        RowLayout {
                            spacing: 5
                            StudioChip {
                                text: "All networks"
                                active: !root.customBindOpen && (Api.settings.bind_host || "0.0.0.0") === "0.0.0.0"
                                onClicked: {
                                    root.customBindOpen = false;
                                    Api.runAction("set_bind_host", { host: "0.0.0.0" });
                                }
                            }
                            StudioChip {
                                text: "Localhost"
                                active: !root.customBindOpen && (Api.settings.bind_host || "0.0.0.0") === "127.0.0.1"
                                onClicked: {
                                    root.customBindOpen = false;
                                    Api.runAction("set_bind_host", { host: "127.0.0.1" });
                                }
                            }
                            StudioChip {
                                text: "Custom IP"
                                active: root.customBindOpen || ((Api.settings.bind_host || "0.0.0.0") !== "0.0.0.0" && (Api.settings.bind_host || "0.0.0.0") !== "127.0.0.1")
                                onClicked: {
                                    root.customBindOpen = !root.customBindOpen;
                                    if (root.customBindOpen) bindHostField.text = Api.settings.bind_host || "";
                                }
                            }
                        }
                    }

                    // Listening on 0.0.0.0 exposes the bridge (and UDP discovery) on every network
                    // this PC joins, including public Wi-Fi. Make that visible and offer one-click
                    // alternatives for the detected Tailscale/VPN/LAN addresses.
                    Rectangle {
                        id: exposureWarning
                        visible: (Api.settings.bind_exposure || "all") === "all"
                        Layout.fillWidth: true
                        implicitHeight: exposureCol.implicitHeight + 18
                        radius: 10
                        color: Theme.alpha(Theme.warning, 0.10)
                        border.width: 1
                        border.color: Theme.alpha(Theme.warning, 0.40)

                        ColumnLayout {
                            id: exposureCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9; leftMargin: 12; rightMargin: 12 }
                            spacing: 6
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text { text: "󰀦"; font.family: Theme.fontMono; font.pixelSize: 13; color: Theme.warning }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Reachable on every network this PC joins (port " + (Api.daemon.port || 8765) + "/tcp"
                                          + (Api.settings.discovery !== false ? ", discovery " + ((Api.daemon.port || 8765) + 1) + "/udp" : "")
                                          + "), including public Wi-Fi. Pairing and device keys still protect access, but binding to your home LAN or Tailscale address reduces exposure."
                                    wrapMode: Text.WordWrap
                                    font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textPrimary
                                }
                            }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 5
                                visible: (Api.settings.bind_candidates || []).length > 0
                                Repeater {
                                    model: Api.settings.bind_candidates || []
                                    delegate: StudioChip {
                                        required property var modelData
                                        text: ({ tailscale: "Tailscale", vpn: "VPN", lan: "LAN" })[modelData.kind] + " · " + modelData.iface + " · " + modelData.ip
                                        onClicked: {
                                            root.customBindOpen = false;
                                            Api.runAction("set_bind_host", { host: modelData.ip });
                                        }
                                    }
                                }
                            }
                        }
                    }

                    RowLayout {
                        visible: root.customBindOpen
                        Layout.fillWidth: true
                        spacing: 8
                        StudioInput {
                            id: bindHostField
                            Layout.fillWidth: true
                            mono: true
                            placeholder: "e.g. 100.64.0.10 or 192.168.1.20"
                            onAccepted: {
                                Api.runAction("set_bind_host", { host: text });
                                root.customBindOpen = false;
                            }
                        }
                        StudioButton {
                            text: "Apply"
                            primary: true
                            compact: true
                            onClicked: {
                                Api.runAction("set_bind_host", { host: bindHostField.text });
                                root.customBindOpen = false;
                            }
                        }
                    }
                }
            }
        }

        // ---- APPEARANCE ---------------------------------------------------
        SectionLabel { text: "APPEARANCE" }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: appRow.implicitHeight + 24

            RowLayout {
                id: appRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 16; rightMargin: 16 }
                spacing: 12

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    Text {
                        Layout.fillWidth: true
                        text: "Automatic Theme Sync"
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        color: Theme.textPrimary
                    }
                    RowLayout {
                        spacing: 8
                        Text {
                            text: Theme.source
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                        }
                        Row {
                            spacing: 4
                            Repeater {
                                model: [Theme.bgBase, Theme.bgElevated, Theme.accent, Theme.accentCyan, Theme.success, Theme.warning, Theme.danger]
                                delegate: Rectangle {
                                    required property color modelData
                                    width: 11; height: 11; radius: 6
                                    color: modelData
                                    border.width: 1
                                    border.color: Theme.alpha(Theme.borderFocus, 0.8)
                                }
                            }
                        }
                    }
                }

                StudioIconBtn {
                    visible: Boolean(Api.settings.theme_sync)
                    icon: "󰑐"
                    size: 28
                    iconSize: 13
                    tooltip: "Sync theme now"
                    onClicked: {
                        Api.refreshTheme();
                        Api.showToast("Theme synced (" + Theme.source + ")", false);
                    }
                }
                StudioSwitch {
                    checked: Boolean(Api.settings.theme_sync)
                    onToggled: (v) => Api.runAction("set_theme_sync", { enabled: v })
                }
            }
        }

        // ---- SYSTEM & FILES -----------------------------------------------
        SectionLabel { text: "SYSTEM & FILES" }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: sysCol.implicitHeight + 24

            ColumnLayout {
                id: sysCol
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16; topMargin: 12 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Received Files"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Api.settings.shared_dir || "~/Downloads/HyprLink"
                            font.family: Theme.fontMono; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideMiddle
                        }
                    }
                    StudioButton {
                        text: "Change"
                        compact: true
                        onClicked: Api.openFolderPickerRequested()
                    }
                    StudioButton {
                        text: "Open"
                        icon: "󰉋"
                        compact: true
                        onClicked: Api.runAction("open_shared_dir")
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Hyprland Dispatchers"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Auto-detects hyprland.lua vs classic hyprland.conf"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    RowLayout {
                        spacing: 5
                        Repeater {
                            model: [
                                { id: "auto", label: "Auto" },
                                { id: "lua", label: "Lua" },
                                { id: "classic", label: "Classic" }
                            ]
                            delegate: StudioChip {
                                required property var modelData
                                text: modelData.label
                                active: (Api.settings.hyprland_mode || "auto") === modelData.id
                                onClicked: Api.runAction("set_hyprland_mode", { mode: modelData.id })
                            }
                        }
                    }
                }

                RowDivider {}

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Virtual Input (/dev/uinput)"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Required for remote trackpad clicks, keyboard, and Macro Pad"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        visible: Boolean(Api.settings.uinput_ready)
                        implicitHeight: 26
                        implicitWidth: okBadge.implicitWidth + 16
                        radius: 13
                        color: Theme.alpha(Theme.success, 0.14)
                        border.width: 1
                        border.color: Theme.alpha(Theme.success, 0.4)
                        RowLayout {
                            id: okBadge
                            anchors.centerIn: parent
                            spacing: 5
                            Text { text: "󰄬"; font.family: Theme.fontMono; font.pixelSize: 11; color: Theme.success }
                            Text { text: "Ready"; font.family: Theme.fontSans; font.pixelSize: 11; font.weight: Font.Medium; color: Theme.success }
                        }
                    }
                    StudioButton {
                        visible: !Api.settings.uinput_ready
                        text: "Enable"
                        icon: "󰌋"
                        primary: true
                        compact: true
                        onClicked: Api.runAction("setup_uinput")
                    }
                }
            }
        }

        // ---- Subtle About footer (hidden inside Settings, not main nav) ---
        Item { Layout.preferredHeight: 6 }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 40
            radius: 10
            color: aboutFootHover.containsMouse ? Theme.alpha(Theme.bgElevated, 0.9) : "transparent"
            border.width: 1
            border.color: aboutFootHover.containsMouse ? Theme.borderSubtle : Theme.alpha(Theme.borderSubtle, 0.45)

            RowLayout {
                anchors { fill: parent; leftMargin: 14; rightMargin: 14 }
                spacing: 8
                Text {
                    text: "󰋽"
                    font.family: Theme.fontMono
                    font.pixelSize: 13
                    color: Theme.textMuted
                }
                Text {
                    text: "About " + (Api.about.app_name || "HyprLink Desktop")
                    font.family: Theme.fontSans
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    color: Theme.textSecondary
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: "v" + (Api.about.version || Api.appVersion) + (Api.about.build_tag && Api.about.build_tag !== ("v" + (Api.about.version || Api.appVersion)) ? "  (" + Api.about.build_tag + ")" : "")
                    font.family: Theme.fontMono
                    font.pixelSize: 11
                    color: Theme.textMuted
                }
                Text {
                    text: "󰅂"
                    font.family: Theme.fontMono
                    font.pixelSize: 13
                    color: Theme.textMuted
                }
            }

            MouseArea {
                id: aboutFootHover
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: aboutPopup.open()
            }
        }
    }

    // ---- About Dialog Popup -----------------------------------------------
    Popup {
        id: aboutPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(460, root.width - 32)
        modal: true
        focus: true
        padding: 20
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        Overlay.modal: Rectangle {
            color: Theme.alpha("#000000", 0.55)
        }

        background: Rectangle {
            radius: 14
            color: Theme.bgSurface
            border.width: 1
            border.color: Theme.borderFocus
        }

        component InfoRow: RowLayout {
            property string label: ""
            property string value: ""
            property bool mono: false
            Layout.fillWidth: true
            spacing: 12
            Text {
                text: parent.label
                font.family: Theme.fontSans
                font.pixelSize: 12
                color: Theme.textMuted
                Layout.preferredWidth: 110
            }
            Text {
                Layout.fillWidth: true
                text: parent.value
                font.family: parent.mono ? Theme.fontMono : Theme.fontSans
                font.pixelSize: parent.mono ? 11 : 12
                color: Theme.textPrimary
                elide: Text.ElideMiddle
                horizontalAlignment: Text.AlignRight
            }
        }

        contentItem: ColumnLayout {
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 12

                Rectangle {
                    width: 44; height: 44; radius: 12
                    color: Theme.alpha(Theme.accent, 0.18)
                    border.width: 1
                    border.color: Theme.alpha(Theme.accent, 0.45)
                    Text {
                        anchors.centerIn: parent
                        text: "󰌷"
                        font.family: Theme.fontMono
                        font.pixelSize: 22
                        color: Theme.accent
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: Api.about.app_name || "HyprLink Desktop"
                        font.family: Theme.fontSans
                        font.pixelSize: 16
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        text: "Version " + (Api.about.version || Api.appVersion) + (Api.about.build_tag ? "  ·  " + Api.about.build_tag : "")
                        font.family: Theme.fontMono
                        font.pixelSize: 11
                        color: Theme.accent
                    }
                }

                StudioIconBtn {
                    icon: "󰅖"
                    tooltip: "Close"
                    onClicked: aboutPopup.close()
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.borderSubtle }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8

                InfoRow { label: "Auth Protocol"; value: "v" + (Api.about.auth_protocol || 2) + " · QR + EC P-256" }
                InfoRow { label: "License"; value: Api.about.license || "GPL-3.0-or-later" }
                InfoRow { label: "Author"; value: Api.about.author || "Raphael Matjeschk" }
                InfoRow { label: "Host / Python"; value: (Api.about.hostname || "localhost") + " · Python " + (Api.about.python_version || "") ; mono: true }
                InfoRow {
                    label: "TLS SHA-256"
                    value: Api.daemon.fingerprint ? (Api.daemon.fingerprint.slice(0, 23) + "…") : "Unavailable"
                    mono: true
                }
                InfoRow { label: "Config"; value: Api.about.config_path || ""; mono: true }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.borderSubtle }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                StudioButton {
                    text: "Copy Info"
                    icon: "󰆏"
                    compact: true
                    onClicked: {
                        const lines = [
                            (Api.about.app_name || "HyprLink Desktop") + " v" + (Api.about.version || Api.appVersion) + (Api.about.build_tag ? " (" + Api.about.build_tag + ")" : ""),
                            "Auth Protocol: v" + (Api.about.auth_protocol || 2),
                            "Host: " + (Api.about.hostname || "") + " · Python " + (Api.about.python_version || ""),
                            "Daemon: " + (Api.daemon.running ? ("running on :" + Api.daemon.port) : "stopped"),
                            "TLS SHA-256: " + (Api.daemon.fingerprint || "none"),
                            "License: " + (Api.about.license || "GPL-3.0-or-later")
                        ];
                        Api.runAction("copy_text", { text: lines.join("\n") });
                    }
                }

                StudioButton {
                    text: "GitHub"
                    icon: "󰊤"
                    compact: true
                    onClicked: Qt.openUrlExternally(Api.about.repo_url || "https://github.com/huhncares-cmd/hyprlink-desktop")
                }

                Item { Layout.fillWidth: true }

                StudioButton {
                    text: "Close"
                    primary: true
                    compact: true
                    onClicked: aboutPopup.close()
                }
            }
        }
    }
}
