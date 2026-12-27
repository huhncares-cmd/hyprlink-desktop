import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import HyprCore
import HyprUi
import HyprViews

Window {
    id: win
    visible: true
    width: 980
    height: 680
    minimumWidth: 720
    minimumHeight: 500
    title: "HyprLink"
    color: Theme.surface

    property string currentPage: "overview"
    readonly property bool narrow: width < 860
    readonly property var pages: [
        { id: "overview", icon: "smartphone", label: I18n.tr("Overview") },
        { id: "clipboard", icon: "content_paste", label: I18n.tr("Clipboard") },
        { id: "assistant", icon: "chat_bubble", label: I18n.tr("Assistant") },
        { id: "settings", icon: "settings", label: I18n.tr("Settings") }
    ].filter(p => p.id === "clipboard" ? !Api.settings.modules || Api.settings.modules.clipboard !== false
        : p.id === "assistant" ? Api.aiEnabled : true)

    function show(page) {
        win.currentPage = page;
        if (page === "assistant") Api.refreshAi(false);
    }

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

    // The ADB check is slow, so it runs once the window is up
    Timer {
        id: fullCheckTimer
        interval: 250
        onTriggered: Api.refreshState(true)
    }

    // Keeps wallpaper colours and phone status current
    Timer {
        interval: 4000
        running: true
        repeat: true
        onTriggered: {
            Api.refreshState(false);
            Api.refreshTheme();
        }
    }

    // Fast poll while the assistant answers, a sign-in is running or a command waits for approval
    Timer {
        interval: 300
        running: Api.aiBusy || Api.oauthBusy || Api.pendingConfirmation !== null
        repeat: true
        onTriggered: Api.pollAiLive()
    }

    FileDialog {
        id: sendFileDialog
        title: I18n.tr("Send file to phone")
        onAccepted: Api.runAction("send_file", { path: String(selectedFile) })
    }

    FolderDialog {
        id: sharedDirDialog
        title: I18n.tr("Folder for received files")
        currentFolder: Api.settings.shared_dir ? ("file://" + Api.settings.shared_dir) : ""
        onAccepted: Api.runAction("set_shared_dir", { path: String(selectedFolder) })
    }

    Connections {
        target: Api
        function onOpenFilePickerRequested() { sendFileDialog.open(); }
        function onOpenFolderPickerRequested() { sharedDirDialog.open(); }
        // Switched off elsewhere (tray, command line) while its page is open
        function onAiEnabledChanged() { if (!Api.aiEnabled && win.currentPage === "assistant") win.show("overview"); }
    }

    // ---- menu -----------------------------------------------------------------
    component NavItem: Rectangle {
        id: nav
        required property var modelData
        readonly property bool active: win.currentPage === modelData.id
        readonly property int badge: modelData.id === "overview" ? Api.pendingPairs.length : 0
        readonly property color ink: active ? Theme.textOnPrimary : Theme.text

        Layout.fillWidth: true
        implicitHeight: win.narrow ? 64 : 50
        radius: height / 2.5
        color: active ? Theme.primary : ma.containsMouse ? Theme.alpha(Theme.text, 0.07) : "transparent"
        Behavior on color { ColorAnimation { duration: 140 } }

        GridLayout {
            anchors { fill: parent; leftMargin: win.narrow ? 2 : 18; rightMargin: win.narrow ? 2 : 14; topMargin: win.narrow ? 9 : 0; bottomMargin: win.narrow ? 7 : 0 }
            columns: win.narrow ? 1 : 3
            columnSpacing: 14
            rowSpacing: 2
            Icon {
                Layout.alignment: win.narrow ? Qt.AlignHCenter : Qt.AlignVCenter
                icon: nav.modelData.icon
                size: 22
                color: nav.active ? Theme.textOnPrimary : Theme.textDim
            }
            UiText {
                Layout.fillWidth: true
                horizontalAlignment: win.narrow ? Text.AlignHCenter : Text.AlignLeft
                text: nav.modelData.label
                strong: nav.active
                size: win.narrow ? 12 : 15
                color: nav.ink
            }
            Rectangle {
                visible: nav.badge > 0 && !win.narrow
                implicitWidth: 22
                implicitHeight: 22
                radius: 11
                color: Theme.error
                UiText { anchors.centerIn: parent; text: nav.badge; small: true; strong: true; color: Theme.surface }
            }
        }

        MouseArea {
            id: ma
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: win.show(nav.modelData.id)
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.preferredWidth: win.narrow ? 124 : 220
            Layout.fillHeight: true
            color: Theme.containerLow

            ColumnLayout {
                anchors { fill: parent; leftMargin: win.narrow ? 8 : 14; rightMargin: win.narrow ? 8 : 14; topMargin: 24; bottomMargin: 14 }
                spacing: 4

                UiText {
                    Layout.fillWidth: true
                    Layout.leftMargin: win.narrow ? 0 : 12
                    Layout.bottomMargin: 18
                    horizontalAlignment: win.narrow ? Text.AlignHCenter : Text.AlignLeft
                    text: "HyprLink"
                    title: true
                    size: win.narrow ? 16 : 23
                }
                Repeater { model: win.pages; delegate: NavItem {} }
                Item { Layout.fillHeight: true }
            }
        }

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

    // ---- short messages ---------------------------------------------------------
    Rectangle {
        id: toast
        property bool shown: false
        anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: shown ? 24 : 8 }
        implicitHeight: Math.max(48, toastText.implicitHeight + 24)
        implicitWidth: Math.min(toastRow.implicitWidth + 44, win.width - 60)
        radius: 24
        color: Api.toastError ? Theme.errorContainer : Theme.text
        opacity: shown ? 1 : 0
        visible: opacity > 0
        z: 60
        Behavior on opacity { NumberAnimation { duration: 160 } }
        Behavior on anchors.bottomMargin { NumberAnimation { duration: 220; easing.type: Easing.OutBack } }

        RowLayout {
            id: toastRow
            anchors.centerIn: parent
            width: Math.min(implicitWidth, parent.width - 44)
            spacing: 10
            Icon { visible: Api.toastError; icon: "error"; size: 20; color: Theme.textOnErrorContainer }
            UiText {
                id: toastText
                Layout.fillWidth: true
                text: Api.toastText
                wrapMode: Text.WordWrap
                size: 14
                color: Api.toastError ? Theme.textOnErrorContainer : Theme.surface
            }
        }

        Timer { id: toastTimer; interval: 2800; onTriggered: toast.shown = false }
        Connections {
            target: Api
            function onToastSeqChanged() {
                toast.shown = true;
                toastTimer.restart();
            }
        }
    }

    HintBubble { z: 70 }
}
