import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Flickable {
    id: root
    contentWidth: width
    contentHeight: sCol.implicitHeight + 36
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    ColumnLayout {
        id: sCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
        spacing: 14

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                text: "Settings"
                font.family: Theme.fontSans
                font.pixelSize: 20
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Text {
                text: "Background service, theme synchronization, and desktop integration"
                font.family: Theme.fontSans
                font.pixelSize: 12
                color: Theme.textMuted
            }
        }

        // ---- Background Daemon Card ---------------------------------------
        StudioCard {
            Layout.fillWidth: true
            implicitHeight: dCol.implicitHeight + 26

            ColumnLayout {
                id: dCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Rectangle {
                        width: 10; height: 10; radius: 5
                        color: Api.daemon.running ? Theme.success : Theme.danger
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: Api.daemon.running ? "Background Service Running" : "Background Service Stopped"
                            font.family: Theme.fontSans
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Api.daemon.running
                                ? ("PID " + (Api.daemon.pid || "—") + " · HTTPS :" + Api.daemon.port + (Api.daemon.ips && Api.daemon.ips.length ? " · " + Api.daemon.ips.join(", ") : ""))
                                : "Start the daemon so your phone can discover this PC on LAN"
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
        }

        // ---- Appearance / Live Theme Sync Card ----------------------------
        StudioCard {
            Layout.fillWidth: true
            implicitHeight: aCol.implicitHeight + 26

            ColumnLayout {
                id: aCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Appearance & Theme Sync"
                            font.family: Theme.fontSans
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Active palette: " + Theme.source
                            font.family: Theme.fontSans
                            font.pixelSize: 12
                            color: Theme.textMuted
                        }
                    }
                    StudioButton {
                        visible: Boolean(Api.settings.theme_sync)
                        text: "Sync Now"
                        icon: "󰏘"
                        compact: true
                        onClicked: {
                            Api.refreshTheme();
                            Api.showToast("Theme synced (" + Theme.source + ")", false);
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Automatic Theme Sync"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Adapt colors automatically from your desktop theme (Quickshell, pywal, KDE, or XDG Portal) and share them with the Android app"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.theme_sync)
                        onToggled: (v) => Api.runAction("set_theme_sync", { enabled: v })
                    }
                }

                RowLayout {
                    spacing: 8
                    Repeater {
                        model: [Theme.bgBase, Theme.bgElevated, Theme.accent, Theme.accentCyan, Theme.success, Theme.warning, Theme.danger]
                        delegate: Rectangle {
                            required property color modelData
                            width: 24; height: 24; radius: 12
                            color: modelData
                            border.width: 1
                            border.color: Theme.borderFocus
                        }
                    }
                }
            }
        }

        // ---- Desktop Integration Card -------------------------------------
        StudioCard {
            Layout.fillWidth: true
            implicitHeight: iCol.implicitHeight + 26

            ColumnLayout {
                id: iCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                spacing: 14

                Text {
                    text: "Desktop Integration"
                    font.family: Theme.fontSans
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Phone Notification Popups"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Show incoming Android notifications as desktop popups (off = muted)"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.phone_notifications)
                        onToggled: (v) => Api.runAction("set_phone_notifications", { enabled: v })
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.alpha(Theme.borderSubtle, 0.7) }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "System Tray Icon"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Show a StatusNotifierItem tray icon for quick actions (disable when using a supported Quickshell bar with built-in HyprLink controls)"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    StudioSwitch {
                        checked: Boolean(Api.settings.tray_icon)
                        onToggled: (v) => Api.runAction("set_tray", { enabled: v })
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.alpha(Theme.borderSubtle, 0.7) }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "AI Assistant (Desktop & Phone)"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Enable the built-in AI chat in this app and show the Assistant tab on your paired Android phone"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    StudioSwitch {
                        checked: Api.aiEnabled
                        onToggled: (v) => Api.runAction("set_ai_enabled", { enabled: v })
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.alpha(Theme.borderSubtle, 0.7) }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Hyprland Dispatcher Mode"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Auto-detects Lua config (hyprland.lua / hl.dsp.*) vs classic hyprland.conf dispatchers"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }
                    }
                    RowLayout {
                        spacing: 6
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

                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.alpha(Theme.borderSubtle, 0.7) }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text {
                                Layout.fillWidth: true
                                text: "Virtual Mouse & Keyboard (/dev/uinput)"
                                font.family: Theme.fontSans
                                font.pixelSize: 13
                                font.weight: Font.Medium
                                color: Theme.textPrimary
                            }
                            Text {
                                Layout.fillWidth: true
                                text: Api.settings.uinput_ready
                                    ? "● Ready — trackpad and remote keyboard input are active"
                                    : "● Permission required — click Enable to install the uaccess rule (no logout needed)"
                                font.family: Theme.fontSans
                                font.pixelSize: 11
                                color: Api.settings.uinput_ready ? Theme.success : Theme.warning
                                wrapMode: Text.WordWrap
                            }
                        }
                        StudioIconBtn {
                            visible: !Api.settings.uinput_ready && Boolean(Api.settings.uinput_command)
                            icon: "󰆏"
                            size: 30
                            iconSize: 13
                            tooltip: "Copy command"
                            onClicked: Api.runAction("copy_text", { text: Api.settings.uinput_command || "" })
                        }
                        StudioButton {
                            visible: !Api.settings.uinput_ready
                            text: "Enable…"
                            icon: "󰌋"
                            primary: true
                            compact: true
                            onClicked: Api.runAction("setup_uinput")
                        }
                    }

                    Rectangle {
                        visible: !Api.settings.uinput_ready && Boolean(Api.settings.uinput_command)
                        Layout.fillWidth: true
                        implicitHeight: sCmdTxt.implicitHeight + 12
                        radius: 6
                        color: Theme.bgBase
                        border.width: 1
                        border.color: Theme.alpha(Theme.borderSubtle, 0.75)

                        TextEdit {
                            id: sCmdTxt
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 8 }
                            text: Api.settings.uinput_command || ""
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.WrapAnywhere
                            font.family: Theme.fontMono
                            font.pixelSize: 10
                            color: Theme.textMuted
                        }
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.alpha(Theme.borderSubtle, 0.7) }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Received Files Folder"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Api.settings.shared_dir || "~/Downloads/HyprLink"
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textMuted
                            elide: Text.ElideMiddle
                        }
                    }
                    StudioButton {
                        text: "Change…"
                        icon: "󰏫"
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
            }
        }
    }
}
