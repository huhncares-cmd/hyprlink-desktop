import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

ColumnLayout {
    id: root
    spacing: 0

    property string query: ""
    property string previewUrl: ""
    property string previewTitle: ""
    property string previewMeta: ""

    function formatSize(bytes) {
        const n = Number(bytes || 0);
        if (!n || n <= 0) return "";
        if (n < 1024) return n + " B";
        if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
        return (n / (1024 * 1024)).toFixed(1) + " MB";
    }

    readonly property var filtered: {
        const list = Api.clipboard || [];
        const q = root.query.trim().toLowerCase();
        if (!q) return list;
        return list.filter(function(item) {
            const hay = (String(item.filename || "") + " " + String(item.text || "")).toLowerCase();
            return hay.indexOf(q) >= 0;
        });
    }

    // ---- Header -----------------------------------------------------------
    Item {
        Layout.fillWidth: true
        implicitHeight: headCol.implicitHeight + 28

        ColumnLayout {
            id: headCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20; bottomMargin: 10 }
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: "Clipboard"
                        font.family: Theme.fontSans
                        font.pixelSize: 20
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Shared clipboard history between your desktop and phone"
                        font.family: Theme.fontSans
                        font.pixelSize: 12
                        color: Theme.textMuted
                        elide: Text.ElideRight
                    }
                }
                StudioButton {
                    Layout.alignment: Qt.AlignVCenter
                    text: "Send Current to Phone"
                    icon: "󰅍"
                    primary: true
                    compact: true
                    onClicked: Api.runAction("send_clipboard")
                }
            }

            StudioInput {
                Layout.fillWidth: true
                placeholder: "Filter clipboard history…"
                onEdited: (val) => root.query = val
            }
        }
    }

    // ---- List -------------------------------------------------------------
    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        leftMargin: 20
        rightMargin: 20
        bottomMargin: 20
        spacing: 8
        clip: true
        model: root.filtered

        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        delegate: StudioCard {
            id: cCard
            required property var modelData
            readonly property bool isImage: cCard.modelData.kind === "image" && Boolean(cCard.modelData.media_id)
            readonly property bool isFile: cCard.modelData.kind === "file" && Boolean(cCard.modelData.media_id)
            readonly property string mediaUrl: isImage ? Api.clipboardMediaUrl(cCard.modelData.media_id) : ""
            readonly property string sizeText: root.formatSize(cCard.modelData.size)

            width: ListView.view ? (ListView.view.width - 40) : 400
            implicitHeight: Math.max(cRow.implicitHeight + 20, isImage ? 68 : 0)

            RowLayout {
                id: cRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                spacing: 12

                // Compact fixed-size thumbnail for image entries (never stretches row height)
                Rectangle {
                    visible: cCard.isImage
                    Layout.preferredWidth: 46
                    Layout.preferredHeight: 46
                    Layout.alignment: Qt.AlignVCenter
                    radius: 8
                    color: Theme.bgElevated
                    border.width: 1
                    border.color: thumbHover.containsMouse ? Theme.accent : Theme.alpha(Theme.borderSubtle, 0.9)
                    clip: true

                    Image {
                        id: thumbImg
                        anchors.fill: parent
                        source: cCard.mediaUrl
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        cache: true
                        smooth: true
                        sourceSize: Qt.size(96, 96)
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: thumbImg.status !== Image.Ready
                        text: "󰋩"
                        font.family: Theme.fontMono
                        font.pixelSize: 18
                        color: Theme.accentCyan
                    }

                    MouseArea {
                        id: thumbHover
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (thumbImg.status === Image.Ready) {
                                root.previewUrl = cCard.mediaUrl;
                                root.previewTitle = String(cCard.modelData.filename || cCard.modelData.text || "Image");
                                root.previewMeta = (cCard.sizeText ? cCard.sizeText + " · " : "") + (cCard.modelData.time || "");
                                imagePreviewPopup.open();
                            }
                        }
                    }
                }

                // Compact icon badge for non-image file entries
                Rectangle {
                    visible: cCard.isFile
                    Layout.preferredWidth: 36
                    Layout.preferredHeight: 36
                    Layout.alignment: Qt.AlignVCenter
                    radius: 8
                    color: Theme.alpha(Theme.accentCyan, 0.14)
                    border.width: 1
                    border.color: Theme.alpha(Theme.accentCyan, 0.3)

                    Text {
                        anchors.centerIn: parent
                        text: "󰈔"
                        font.family: Theme.fontMono
                        font.pixelSize: 16
                        color: Theme.accentCyan
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: (cCard.isImage || cCard.isFile)
                            ? String(cCard.modelData.filename || cCard.modelData.text || "Media")
                            : String(cCard.modelData.text || "").replace(/\s+/g, " ").trim()
                        textFormat: Text.PlainText
                        font.family: (cCard.isImage || cCard.isFile) ? Theme.fontSans : Theme.fontMono
                        font.pixelSize: 12
                        font.weight: (cCard.isImage || cCard.isFile) ? Font.Medium : Font.Normal
                        color: Theme.textPrimary
                        wrapMode: Text.WrapAnywhere
                        maximumLineCount: (cCard.isImage || cCard.isFile) ? 1 : 3
                        elide: Text.ElideRight
                    }
                    Text {
                        Layout.fillWidth: true
                        text: {
                            const parts = [];
                            if (cCard.isImage) parts.push("Image");
                            else if (cCard.isFile) parts.push("File");
                            else parts.push(cCard.modelData.source || "desktop");
                            if (cCard.sizeText) parts.push(cCard.sizeText);
                            if (cCard.modelData.time) parts.push(cCard.modelData.time);
                            if (cCard.isImage && thumbImg.status === Image.Ready) parts.push("Click preview to enlarge");
                            return parts.join(" · ");
                        }
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textMuted
                        elide: Text.ElideRight
                    }
                }

                StudioIconBtn {
                    icon: "󰆏"
                    tooltip: "Copy"
                    onClicked: Api.runAction("copy_text", {
                        text: cCard.modelData.text || "",
                        media_id: cCard.modelData.media_id || ""
                    })
                }
                StudioIconBtn {
                    icon: "󰄜"
                    tooltip: "Send to Phone"
                    onClicked: Api.runAction("send_clip_item", {
                        text: cCard.modelData.text || "",
                        media_id: cCard.modelData.media_id || ""
                    })
                }
            }
        }

        Text {
            anchors.centerIn: parent
            visible: root.filtered.length === 0
            text: root.query ? "No matching clipboard entries" : "Clipboard history is empty"
            font.family: Theme.fontSans
            font.pixelSize: 13
            color: Theme.textMuted
        }
    }

    // ---- Full-size Image Lightbox Popup -----------------------------------
    Popup {
        id: imagePreviewPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        padding: 14
        width: Math.min(parent ? parent.width - 64 : 640, 680)
        height: Math.min(parent ? parent.height - 64 : 460, 500)

        background: Rectangle {
            radius: 14
            color: Theme.bgSurface
            border.width: 1
            border.color: Theme.borderFocus
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: root.previewTitle
                        textFormat: Text.PlainText
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: root.previewMeta.length > 0
                        text: root.previewMeta
                        textFormat: Text.PlainText
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textMuted
                    }
                }
                StudioIconBtn {
                    icon: "󰅖"
                    tooltip: "Close"
                    onClicked: imagePreviewPopup.close()
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 10
                color: Theme.bgBase
                border.width: 1
                border.color: Theme.alpha(Theme.borderSubtle, 0.7)
                clip: true

                Image {
                    anchors { fill: parent; margins: 8 }
                    source: imagePreviewPopup.visible ? root.previewUrl : ""
                    fillMode: Image.PreserveAspectFit
                    asynchronous: true
                    smooth: true
                }
            }
        }
    }
}
