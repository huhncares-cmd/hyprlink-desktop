import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

ColumnLayout {
    id: root
    spacing: 14

    property string query: ""
    readonly property real side: Math.max(26, (width - 1080) / 2)
    property var preview: ({})

    function formatSize(bytes) {
        const n = Number(bytes || 0);
        if (!n || n <= 0) return "";
        if (n < 1024) return n + " B";
        if (n < 1024 * 1024) return I18n.decimal(n / 1024, 1) + " KB";
        return I18n.decimal(n / (1024 * 1024), 1) + " MB";
    }

    readonly property var filtered: {
        const q = root.query.trim().toLowerCase();
        if (!q) return Api.clipboard;
        return Api.clipboard.filter(item => (String(item.filename || "") + " " + String(item.text || "")).toLowerCase().indexOf(q) >= 0);
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: root.side
        Layout.rightMargin: root.side
        Layout.topMargin: 24
        Layout.minimumHeight: 40
        spacing: 8
        UiText { Layout.fillWidth: true; text: I18n.tr("Clipboard"); title: true; size: 30 }
        Button { text: I18n.tr("Send to phone"); icon: "content_paste_go"; primary: true; implicitHeight: 46; onClicked: Api.runAction("send_clipboard") }
    }
    TextField {
        Layout.fillWidth: true
        Layout.leftMargin: root.side
        Layout.rightMargin: root.side
        icon: "search"
        placeholder: I18n.tr("Search clipboard history")
        onEdited: (value) => root.query = value
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        ListView {
            id: list
            anchors { fill: parent; leftMargin: root.side; rightMargin: root.side }
            bottomMargin: 26
            spacing: 3
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: root.filtered

            delegate: ListItem {
                id: entry
                required property var modelData
                required property int index
                readonly property bool isImage: modelData.kind === "image" && Boolean(modelData.media_id)
                readonly property bool isFile: modelData.kind === "file" && Boolean(modelData.media_id)
                readonly property string size: root.formatSize(modelData.size)
                readonly property var payload: ({ text: modelData.text || "", media_id: modelData.media_id || "" })

                width: list.width
                first: index === 0
                last: index === list.count - 1
                interactive: isImage
                title: isImage || isFile ? String(modelData.filename || modelData.text || I18n.tr("File")) : String(modelData.text || "").replace(/\s+/g, " ").trim()
                subtitle: [isImage ? I18n.tr("Image") : isFile ? I18n.tr("File") : I18n.tr("Text"), size, modelData.time].filter(Boolean).join(", ")
                leading: Loader {
                    active: entry.isImage || entry.isFile
                    visible: active
                    sourceComponent: Thumbnail {
                        source: entry.isImage ? Api.clipboardMediaUrl(entry.modelData.media_id) : ""
                        fallback: entry.isImage ? "image" : "insert_drive_file"
                        cover: entry.shade
                    }
                }
                onClicked: {
                    root.preview = { url: Api.clipboardMediaUrl(modelData.media_id), title: title, details: subtitle, payload: payload };
                    lightbox.open();
                }

                IconButton { icon: "content_copy"; iconSize: 20; hint: I18n.tr("Copy"); onClicked: Api.runAction("copy_text", entry.payload) }
                IconButton { icon: "mobile_screen_share"; hint: I18n.tr("Send to phone"); onClicked: Api.runAction("send_clip_item", entry.payload) }
            }
        }
        ScrollHandle { view: list; x: parent.width - width - 4 }

        UiText {
            anchors.centerIn: parent
            visible: list.count === 0
            muted: true
            text: root.query ? I18n.tr("No results") : I18n.tr("Copied items appear here")
        }
    }

    Dialog {
        id: lightbox
        cardWidth: 720
        title: root.preview.title || ""

        Image {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(440, root.height - 200)
            source: lightbox.shown ? root.preview.url || "" : ""
            fillMode: Image.PreserveAspectFit
            asynchronous: true
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 6
            spacing: 8
            UiText { Layout.fillWidth: true; text: root.preview.details || ""; muted: true; size: 14 }
            Button { text: I18n.tr("Copy"); icon: "content_copy"; onClicked: Api.runAction("copy_text", root.preview.payload) }
            Button { text: I18n.tr("Send to phone"); icon: "mobile_screen_share"; primary: true; onClicked: Api.runAction("send_clip_item", root.preview.payload) }
        }
    }
}
