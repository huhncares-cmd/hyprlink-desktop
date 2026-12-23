import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

ApplicationWindow {
    id: win
    visible: true
    width: 460
    height: Math.max(138, rootCol.implicitHeight + 28)
    minimumWidth: 380
    maximumWidth: 560
    minimumHeight: height
    maximumHeight: height
    flags: Qt.Dialog | Qt.WindowStaysOnTopHint
    title: "HyprLink Reply"
    color: Theme.bgSurface

    property string appName: "Phone"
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
            else if (a.startsWith("--theme=")) {
                try {
                    Theme.apply(JSON.parse(a.slice(8)));
                } catch (e) {}
            }
        }
        win.title = "Reply (" + appName + ")";
        replyField.forceActiveFocus();
    }

    Shortcut {
        sequence: "Escape"
        onActivated: Qt.quit()
    }

    Rectangle {
        anchors.fill: parent
        color: "transparent"
        border.width: 1
        border.color: Theme.alpha(Theme.accent, 0.45)
    }

    ColumnLayout {
        id: rootCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
        spacing: 10

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                Layout.fillWidth: true
                text: "Reply to " + win.appName
                textFormat: Text.PlainText
                font.family: Theme.fontSans
                font.pixelSize: 13
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                elide: Text.ElideRight
            }
            Text {
                Layout.fillWidth: true
                visible: win.headerText.length > 0
                text: win.headerText
                textFormat: Text.PlainText
                font.family: Theme.fontSans
                font.pixelSize: 11
                color: Theme.textMuted
                elide: Text.ElideRight
                maximumLineCount: 2
                wrapMode: Text.WordWrap
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            TextField {
                id: replyField
                Layout.fillWidth: true
                Layout.preferredHeight: 36
                placeholderText: "Type reply and press Enter…"
                placeholderTextColor: Theme.textMuted
                color: Theme.textPrimary
                selectionColor: Theme.alpha(Theme.accent, 0.35)
                selectedTextColor: Theme.textPrimary
                font.family: Theme.fontSans
                font.pixelSize: 13
                leftPadding: 11
                rightPadding: 11
                verticalAlignment: TextInput.AlignVCenter
                Keys.onReturnPressed: win.submitReply()
                Keys.onEnterPressed: win.submitReply()
                background: Rectangle {
                    radius: Theme.radiusSm
                    color: Theme.bgBase
                    border.width: 1
                    border.color: replyField.activeFocus ? Theme.accent : Theme.borderSubtle
                }
            }

            StudioButton {
                text: "Send"
                primary: true
                compact: true
                enabled: replyField.text.trim().length > 0
                onClicked: win.submitReply()
            }
        }
    }
}
