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
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: "Appearance"
                            font.family: Theme.fontSans
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Automatically synced from: " + Theme.source
                            font.family: Theme.fontSans
                            font.pixelSize: 12
                            color: Theme.textMuted
                        }
                    }
                    StudioButton {
                        text: "Sync Theme"
                        icon: "󰏘"
                        compact: true
                        onClicked: {
                            Api.refreshTheme();
                            Api.showToast("Theme synced (" + Theme.source + ")", false);
                        }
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
                            text: "System Tray Icon"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Show StatusNotifierItem tray icon for quick actions (disable if using Quickshell bar)"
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
                            text: "Enable built-in AI chat in this app and expose the Assistant tab on your paired phone"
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
                            text: "Auto-detects hyprland.lua (hl.dsp.*) vs classic hyprland.conf"
                            font.family: Theme.fontSans
                            font.pixelSize: 11
                            color: Theme.textMuted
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

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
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
                        }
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
