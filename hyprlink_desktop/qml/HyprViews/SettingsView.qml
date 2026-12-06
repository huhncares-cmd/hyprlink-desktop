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
            implicitHeight: svcRow.implicitHeight + 24

            RowLayout {
                id: svcRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 16; rightMargin: 16 }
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

        // ---- FEATURES -----------------------------------------------------
        SectionLabel { text: "FEATURES" }

        StudioCard {
            Layout.fillWidth: true
            implicitHeight: featCol.implicitHeight + 24

            ColumnLayout {
                id: featCol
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
                            text: "Phone Notifications"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Show incoming Android notifications as desktop popups"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.phone_notifications)
                        onToggled: (v) => Api.runAction("set_phone_notifications", { enabled: v })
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
                            text: "AI Assistant"
                            font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.Medium; color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Enable built-in AI chat in this app and on your paired phone"
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                    StudioSwitch {
                        checked: Api.aiEnabled
                        onToggled: (v) => Api.runAction("set_ai_enabled", { enabled: v })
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
                            text: "Disable when using a supported Quickshell bar with HyprLink controls"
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
    }
}
