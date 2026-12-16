import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window
import HyprCore
import HyprUi
import HyprViews

ApplicationWindow {
    id: win
    visible: true
    width: 900
    height: 620
    minimumWidth: 720
    minimumHeight: 500
    title: "HyprLink"
    color: Theme.bgBase

    property string currentPage: "overview"

    Component.onCompleted: {
        Api.initFromArgs();
        if (Api.initialPage) win.currentPage = Api.initialPage;
        Api.refreshTheme();
        Api.refreshState(false);
        Api.refreshAi(false);
        fullCheckTimer.start();
        if (Api.openSendFileOnStart) {
            Qt.callLater(function() { sendFileDialog.open(); });
        }
    }

    // Deferred full ADB check so startup is instant (<50ms)
    Timer {
        id: fullCheckTimer
        interval: 250
        repeat: false
        onTriggered: Api.refreshState(true)
    }

    // Periodic state + theme sync (keeps wallpaper palette & phone status live)
    Timer {
        interval: 4000
        running: true
        repeat: true
        onTriggered: {
            Api.refreshState(false);
            Api.refreshTheme();
        }
    }

    // Fast 300ms poll while AI is streaming, OAuth login is in progress, or a confirmation is pending
    Timer {
        interval: 300
        running: Api.aiBusy || Api.oauthBusy || Api.pendingConfirmation !== null
        repeat: true
        onTriggered: Api.pollAiLive()
    }

    // Native Wayland / XDG Portal file & folder pickers
    FileDialog {
        id: sendFileDialog
        title: "Send File to Phone"
        onAccepted: Api.runAction("send_file", { path: String(selectedFile) })
    }

    FolderDialog {
        id: sharedDirDialog
        title: "Choose Received Files Folder"
        currentFolder: Api.settings.shared_dir ? ("file://" + Api.settings.shared_dir) : ""
        onAccepted: Api.runAction("set_shared_dir", { path: String(selectedFolder) })
    }

    Connections {
        target: Api
        function onOpenFilePickerRequested() {
            sendFileDialog.open();
        }
        function onOpenFolderPickerRequested() {
            sharedDirDialog.open();
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        // ==== LEFT NAVIGATION RAIL =========================================
        Rectangle {
            Layout.preferredWidth: 184
            Layout.fillHeight: true
            color: Theme.bgSurface

            Rectangle {
                anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
                width: 1
                color: Theme.alpha(Theme.borderSubtle, 0.85)
            }

            ColumnLayout {
                anchors { fill: parent; margins: 12 }
                spacing: 6

                // App Brand Header
                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 10
                    spacing: 10

                    Rectangle {
                        width: 34; height: 34; radius: 10
                        color: Theme.alpha(Theme.accent, 0.14)
                        border.width: 1
                        border.color: Theme.alpha(Theme.accent, 0.35)

                        Image {
                            anchors { fill: parent; margins: 5 }
                            source: Api.iconPath ? ("file://" + Api.iconPath) : ""
                            fillMode: Image.PreserveAspectFit
                            smooth: true
                            visible: status === Image.Ready
                        }
                        Text {
                            anchors.centerIn: parent
                            visible: !Api.iconPath
                            text: "󰄜"
                            font.family: Theme.fontMono
                            font.pixelSize: 16
                            color: Theme.accent
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        Text {
                            text: "HyprLink"
                            font.family: Theme.fontSans
                            font.pixelSize: 15
                            font.weight: Font.Bold
                            color: Theme.textPrimary
                        }
                        RowLayout {
                            spacing: 5
                            Rectangle {
                                width: 7; height: 7; radius: 4
                                color: Api.daemon.running ? Theme.success : Theme.danger
                            }
                            Text {
                                text: Api.daemon.running ? "Running" : "Stopped"
                                font.family: Theme.fontSans
                                font.pixelSize: 11
                                color: Api.daemon.running ? Theme.success : Theme.danger
                            }
                        }
                    }
                }

                // Navigation items
                component NavItem: Rectangle {
                    id: nav
                    property string pageId: ""
                    property string icon: ""
                    property string label: ""
                    property int badge: 0
                    readonly property bool active: win.currentPage === pageId

                    Layout.fillWidth: true
                    implicitHeight: 36
                    radius: Theme.radiusSm
                    color: active ? Theme.alpha(Theme.accent, 0.18) : (navMa.containsMouse ? Theme.bgHover : "transparent")
                    border.width: active ? 1 : 0
                    border.color: Theme.alpha(Theme.accent, 0.4)
                    Behavior on color { ColorAnimation { duration: 110 } }

                    RowLayout {
                        anchors { fill: parent; leftMargin: 11; rightMargin: 10 }
                        spacing: 10
                        Text {
                            text: nav.icon
                            font.family: Theme.fontMono
                            font.pixelSize: 15
                            color: nav.active ? Theme.accent : Theme.textSecondary
                        }
                        Text {
                            Layout.fillWidth: true
                            text: nav.label
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: nav.active ? Font.DemiBold : Font.Normal
                            color: nav.active ? Theme.textPrimary : Theme.textSecondary
                        }
                        Rectangle {
                            visible: nav.badge > 0
                            implicitHeight: 18
                            implicitWidth: Math.max(18, bTxt.implicitWidth + 8)
                            radius: 9
                            color: Theme.accent
                            Text {
                                id: bTxt
                                anchors.centerIn: parent
                                text: String(nav.badge)
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.weight: Font.Bold
                                color: Theme.bgBase
                            }
                        }
                    }

                    MouseArea {
                        id: navMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            win.currentPage = nav.pageId;
                            if (nav.pageId === "assistant") Api.refreshAi(false);
                        }
                    }
                }

                NavItem { pageId: "overview"; icon: "󰄜"; label: "Overview"; badge: Api.pendingPairs.length }
                NavItem {
                    visible: !Api.settings.modules || Api.settings.modules.clipboard !== false
                    pageId: "clipboard"; icon: "󰅍"; label: "Clipboard"
                }
                NavItem { pageId: "assistant"; icon: "󰚩"; label: "Assistant" }
                NavItem { pageId: "settings"; icon: "󰒓"; label: "Settings" }

                Item { Layout.fillHeight: true }

                // Compact phone status footer inside rail
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: footCol.implicitHeight + 16
                    radius: Theme.radiusSm
                    color: Theme.bgElevated
                    border.width: 1
                    border.color: Theme.alpha(Theme.borderSubtle, 0.75)

                    ColumnLayout {
                        id: footCol
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 8 }
                        spacing: 3
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Rectangle {
                                width: 7; height: 7; radius: 4
                                color: Api.phone.connected ? Theme.success : Theme.textMuted
                            }
                            Text {
                                Layout.fillWidth: true
                                text: Api.phone.name || "Phone"
                                textFormat: Text.PlainText
                                font.family: Theme.fontSans
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                                elide: Text.ElideRight
                            }
                            Text {
                                visible: Api.phone.battery >= 0
                                text: Api.phone.battery + "%"
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                color: Theme.accent
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Theme.source
                            font.family: Theme.fontSans
                            font.pixelSize: 10
                            color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        // ==== RIGHT CONTENT AREA ===========================================
        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: ({ overview: 0, clipboard: 1, assistant: 2, settings: 3 })[win.currentPage] ?? 0

            OverviewView {}
            ClipboardView {}
            AssistantView {}
            SettingsView {}
        }
    }

    // ==== FLOATING TOAST BANNER ============================================
    Rectangle {
        id: toast
        property bool shown: false
        anchors { right: parent.right; bottom: parent.bottom; margins: 18 }
        implicitHeight: 36
        implicitWidth: toastRow.implicitWidth + 24
        radius: 18
        color: Api.toastError ? Theme.danger : Theme.bgElevated
        border.width: 1
        border.color: Api.toastError ? Theme.danger : Theme.accent
        opacity: shown ? 1.0 : 0.0
        visible: opacity > 0.01
        Behavior on opacity { NumberAnimation { duration: 180 } }

        RowLayout {
            id: toastRow
            anchors.centerIn: parent
            spacing: 8
            Text {
                text: Api.toastError ? "󰀨" : "󰄬"
                font.family: Theme.fontMono
                font.pixelSize: 13
                color: Api.toastError ? Theme.bgBase : Theme.accent
            }
            Text {
                text: Api.toastText
                textFormat: Text.PlainText
                font.family: Theme.fontSans
                font.pixelSize: 12
                font.weight: Font.Medium
                color: Api.toastError ? Theme.bgBase : Theme.textPrimary
            }
        }

        Timer {
            id: toastTimer
            interval: 2800
            onTriggered: toast.shown = false
        }

        Connections {
            target: Api
            function onToastSeqChanged() {
                toast.shown = true;
                toastTimer.restart();
            }
        }
    }
}
