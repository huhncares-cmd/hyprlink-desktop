import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Small window that asks for the reply to a phone notification. notifications.py reads the answer.
Window {
    id: win
    visible: true
    // One fixed size: tiling compositors float such windows
    width: 480
    height: Math.max(166, column.implicitHeight + 40)
    minimumWidth: width
    maximumWidth: width
    minimumHeight: height
    maximumHeight: height
    flags: Qt.Dialog | Qt.WindowStaysOnTopHint
    title: "HyprLink"
    color: Theme.surface

    property string appName: I18n.tr("Phone")
    property string headerText: ""

    function submitReply() {
        const msg = replyField.text.trim();
        if (msg.length > 0) {
            console.log("HYPRLINK_REPLY:" + encodeURIComponent(msg));
        }
        Qt.quit();
    }

    function loadContext(path) {
        const xhr = new XMLHttpRequest();
        xhr.open("GET", "file://" + path, false);
        xhr.send();
        try {
            const ctx = JSON.parse(xhr.responseText);
            appName = String(ctx.app || appName);
            headerText = String(ctx.header || "");
        } catch (e) {}
    }

    Component.onCompleted: {
        const args = Qt.application.arguments || [];
        for (let i = 0; i < args.length; i++) {
            const a = String(args[i]);
            if (a.startsWith("--context-file=")) loadContext(a.slice(15));
            else if (a.startsWith("--language=")) I18n.language = a.slice(11);
            else if (a.startsWith("--theme=")) {
                try {
                    Theme.apply(JSON.parse(a.slice(8)));
                } catch (e) {}
            }
        }
        win.title = I18n.tr("Reply ({app})", { app: appName });
        replyField.focusInput();
    }

    Shortcut {
        sequence: "Escape"
        onActivated: Qt.quit()
    }

    ColumnLayout {
        id: column
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
        spacing: 14

        ColumnLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 4
            spacing: 2
            UiText { Layout.fillWidth: true; text: I18n.tr("Reply"); title: true; size: 24 }
            UiText { Layout.fillWidth: true; text: win.headerText || win.appName; muted: true; size: 14; wrapMode: Text.WordWrap; maximumLineCount: 2 }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            TextField {
                id: replyField
                Layout.fillWidth: true
                implicitHeight: 52
                placeholder: I18n.tr("Your reply")
                onAccepted: win.submitReply()
                onCancelled: Qt.quit()
            }
            IconButton { icon: "send"; active: true; size: 52; iconSize: 24; enabled: replyField.text.trim().length > 0; onClicked: win.submitReply() }
        }
    }
}
