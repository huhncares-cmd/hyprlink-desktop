pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// One chat message. Assistant replies are plain text; reasoning, steps and executed
// commands sit behind a single line that expands.
ColumnLayout {
    id: view
    required property var message
    property string liveStatus: ""
    signal copyRequested(string text)

    function statusText(status) {
        const known = {
            running: I18n.tr("Running"), awaiting_confirmation: I18n.tr("Waiting for approval"),
            blocked: I18n.tr("Blocked"), rejected: I18n.tr("Denied"), timeout: I18n.tr("Timed out")
        };
        if (status.startsWith("exit ")) return I18n.tr("Exit code {n}", { n: status.slice(5) });
        return known[status] || I18n.tr("Failed");
    }

    readonly property bool isUser: message.role === "user"
    readonly property bool streaming: !!message.streaming
    readonly property var steps: message.steps || []
    readonly property var actions: message.actions || []
    readonly property string thinking: (message.thinking || "").trim()
    readonly property bool hasDetails: !isUser && (steps.length > 0 || actions.length > 0 || thinking.length > 0)
    property bool expanded: false
    readonly property var blocks: Markdown.parse(message.text || "", Theme)

    readonly property color code: Theme.containerLowest

    spacing: 4

    // ---- user message ----------------------------------------------------------
    Rectangle {
        visible: view.isUser
        Layout.alignment: Qt.AlignRight
        Layout.maximumWidth: view.width * 0.85
        implicitWidth: userText.width + 32
        implicitHeight: userText.implicitHeight + 22
        radius: 22
        bottomRightRadius: 8
        color: Theme.primaryContainer

        // Width without wrapping. The TextEdit's own implicitWidth follows its width, which can loop.
        Text {
            id: userMeasure
            visible: false
            text: view.isUser ? view.message.text || "" : ""
            textFormat: Text.PlainText
            font: userText.font
        }
        TextEdit {
            id: userText
            x: 16
            y: 11
            width: Math.min(Math.ceil(userMeasure.implicitWidth) + 2, view.width * 0.85 - 32)
            text: userMeasure.text
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.Wrap
            color: Theme.textOnPrimaryContainer
            selectionColor: Theme.alpha(Theme.primary, 0.4)
            font.family: Theme.fontSans
            font.pixelSize: Theme.fontSize
            font.variableAxes: Theme.axes(Theme.fontSize, 450, 0)
        }
    }

    // ---- reasoning, steps and commands ---------------------------------------------
    Item {
        visible: view.hasDetails || (view.streaming && view.liveStatus !== "")
        Layout.fillWidth: true
        Layout.leftMargin: 8
        Layout.topMargin: 4
        implicitHeight: 24

        RowLayout {
            anchors.fill: parent
            spacing: 5

            Icon {
                icon: view.streaming ? "sync" : (view.expanded ? "expand_less" : "expand_more")
                size: 18
                RotationAnimation on rotation {
                    running: view.streaming
                    loops: Animation.Infinite
                    from: 360
                    to: 0
                    duration: 1400
                }
            }
            UiText {
                Layout.fillWidth: true
                size: 13
                muted: true
                text: {
                    if (view.streaming && view.liveStatus) return view.liveStatus;
                    const parts = [];
                    if (view.actions.length) parts.push(view.actions.length === 1 ? I18n.tr("1 command") : I18n.tr("{n} commands", { n: view.actions.length }));
                    if (view.steps.length) parts.push(view.steps.length === 1 ? I18n.tr("1 step") : I18n.tr("{n} steps", { n: view.steps.length }));
                    if (view.thinking) parts.push(I18n.tr("reasoning"));
                    const line = parts.join(", ");
                    return line.charAt(0).toUpperCase() + line.slice(1);
                }
            }
        }

        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: view.expanded = !view.expanded
        }
    }

    ColumnLayout {
        visible: (view.expanded || (view.streaming && view.thinking.length > 0)) && view.hasDetails
        Layout.fillWidth: true
        Layout.leftMargin: 31
        Layout.bottomMargin: 6
        spacing: 8

        TextEdit {
            visible: view.thinking.length > 0
            Layout.fillWidth: true
            text: view.thinking
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.Wrap
            color: Theme.textDim
            font.family: Theme.fontSans
            font.pixelSize: 13
        }

        Repeater {
            model: view.actions
            delegate: ColumnLayout {
                id: act
                required property var modelData
                readonly property bool done: modelData.status === "ok" || modelData.status === "saved"
                Layout.fillWidth: true
                spacing: 3
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    UiText { Layout.fillWidth: true; text: act.modelData.description || I18n.tr("Command"); size: 13; strong: true }
                    UiText {
                        visible: !act.done
                        text: view.statusText(String(act.modelData.status || ""))
                        size: 13
                        color: act.modelData.status === "running" ? Theme.textDim : Theme.error
                    }
                }
                TextEdit {
                    Layout.fillWidth: true
                    text: (act.modelData.command || "") + (act.modelData.output ? "\n" + act.modelData.output : "")
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.WrapAnywhere
                    color: Theme.textDim
                    font.family: Theme.fontMono
                    font.pixelSize: 13
                }
            }
        }

        Repeater {
            model: view.actions.length === 0 ? view.steps : []
            delegate: UiText {
                required property var modelData
                Layout.fillWidth: true
                text: (modelData.time ? modelData.time + "  " : "") + (modelData.title || "")
                size: 13
                muted: true
            }
        }
    }

    // ---- reply: short ones hug their text, code and tables use the full width -------
    Rectangle {
        id: bubble
        visible: !view.isUser && view.blocks.length > 0
        property int created: 0          // itemAt() is no binding dependency, so count the rows as they appear
        readonly property real natural: {
            let widest = created * 0;
            for (let i = 0; i < body.count; i++) {
                const item = body.itemAt(i);
                if (item) widest = Math.max(widest, item.natural);
            }
            return widest;
        }
        Layout.preferredWidth: Math.min(view.width - 20, natural + 34)
        implicitHeight: bodyColumn.implicitHeight + 24
        radius: 22
        bottomLeftRadius: 8
        color: Theme.container

        ColumnLayout {
            id: bodyColumn
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12; leftMargin: 16; rightMargin: 16 }
            spacing: 6

            Repeater {
                id: body
                model: view.isUser ? [] : view.blocks
                onItemAdded: bubble.created++
                delegate: Loader {
                    id: block
                    required property var modelData
                    readonly property real natural: modelData.type === "rich" ? measure.implicitWidth : 10000
                    property var blockData: modelData
                    Layout.fillWidth: true

                    // Width of the text without wrapping
                    Text {
                        id: measure
                        visible: false
                        text: block.modelData.type === "rich" ? block.modelData.html || "" : ""
                        textFormat: Text.RichText
                        font.family: Theme.fontSans
                        font.pixelSize: Theme.fontSize
                    }

                    sourceComponent: ({ rich: richBlock, quote: quoteBlock, code: codeBlock, table: tableBlock, divider: dividerBlock })[modelData.type]
                }
            }
        }
    }

    Component {
        id: richBlock
        Text {
            property var blockData: parent ? parent.blockData : ({})
            width: parent ? parent.width : 0
            text: blockData.html || ""
            textFormat: Text.RichText
            wrapMode: Text.Wrap
            color: Theme.text
            linkColor: Theme.primary
            font.family: Theme.fontSans
            font.pixelSize: Theme.fontSize
            onLinkActivated: (link) => {
                if (/^(https?:\/\/|mailto:)/i.test(String(link || ""))) {
                    Qt.openUrlExternally(link);
                }
            }
        }
    }

    Component {
        id: quoteBlock
        Item {
            property var blockData: parent ? parent.blockData : ({})
            width: parent ? parent.width : 0
            implicitHeight: quoteText.implicitHeight
            Rectangle { width: 4; height: parent.height; radius: 2; color: Theme.outlineVariant }
            Text {
                id: quoteText
                x: 14
                width: parent.width - 14
                text: parent.blockData.html || ""
                textFormat: Text.RichText
                wrapMode: Text.Wrap
                color: Theme.textDim
                font.family: Theme.fontSans
                font.pixelSize: Theme.fontSize
            }
        }
    }

    Component {
        id: dividerBlock
        Rectangle { width: parent ? parent.width : 0; implicitHeight: 1; color: Theme.outlineVariant }
    }

    Component {
        id: codeBlock
        Rectangle {
            id: code
            property var blockData: parent ? parent.blockData : ({})
            width: parent ? parent.width : 0
            implicitHeight: codeFlick.height + 44
            radius: 16
            color: view.code

            UiText {
                x: 14
                y: 9
                text: code.blockData.lang || "code"
                small: true
                muted: true
            }
            IconButton {
                anchors { right: parent.right; top: parent.top; margins: 4 }
                size: 30
                icon: "content_copy"
                onClicked: view.copyRequested(code.blockData.code || "")
            }
            Flickable {
                id: codeFlick
                x: 14
                y: 32
                width: parent.width - 28
                height: codeText.implicitHeight + 4
                contentWidth: Math.max(width, codeText.implicitWidth)
                flickableDirection: Flickable.HorizontalFlick
                boundsBehavior: Flickable.StopAtBounds
                clip: true
                TextEdit {
                    id: codeText
                    text: code.blockData.html || ""
                    textFormat: TextEdit.RichText
                    readOnly: true
                    selectByMouse: true
                    color: Theme.text
                    font.family: Theme.fontMono
                    font.pixelSize: 13
                }
            }
        }
    }

    Component {
        id: tableBlock
        Item {
            id: table
            property var blockData: parent ? parent.blockData : ({})
            readonly property int columns: (blockData.header || []).length
            readonly property real cellWidth: Math.max(110, width / Math.max(1, columns))
            width: parent ? parent.width : 0
            implicitHeight: tableFlick.height

            Rectangle {
                anchors.fill: parent
                radius: 16
                color: view.code

                Flickable {
                    id: tableFlick
                    width: parent.width
                    height: grid.implicitHeight
                    contentWidth: Math.max(width, grid.implicitWidth)
                    flickableDirection: Flickable.HorizontalFlick
                    boundsBehavior: Flickable.StopAtBounds

                    Column {
                        id: grid
                        Repeater {
                            model: [table.blockData.header || []].concat(table.blockData.rows || [])
                            delegate: Row {
                                id: tableRow
                                required property var modelData
                                required property int index
                                Repeater {
                                    model: tableRow.modelData
                                    delegate: Rectangle {
                                        required property string modelData
                                        width: table.cellWidth
                                        height: cellText.implicitHeight + 14
                                        required property int index
                                        color: tableRow.index === 0 ? Theme.containerHighest : "transparent"
                                        topLeftRadius: tableRow.index === 0 && index === 0 ? 16 : 0
                                        topRightRadius: tableRow.index === 0 && index === table.columns - 1 ? 16 : 0
                                        Text {
                                            id: cellText
                                            x: 12
                                            y: 7
                                            width: parent.width - 20
                                            text: parent.modelData
                                            textFormat: Text.RichText
                                            wrapMode: Text.Wrap
                                            color: Theme.text
                                            font.family: Theme.fontSans
                                            font.pixelSize: 13
                                            font.variableAxes: Theme.axes(13, tableRow.index === 0 ? 600 : 450, 0)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            IconButton {
                anchors { right: parent.right; top: parent.top; margins: 3 }
                size: 26
                icon: "content_copy"
                visible: tableHover.hovered
                onClicked: view.copyRequested(table.blockData.raw || "")
            }
            HoverHandler { id: tableHover }
        }
    }

    // ---- copy and time, in the gap below the reply -----------------------------------
    Item {
        visible: !view.isUser && !view.streaming && (view.message.text || "") !== ""
        implicitWidth: footer.implicitWidth
        implicitHeight: 10
        RowLayout {
            id: footer
            spacing: 4
            opacity: hover.hovered ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 120 } }
            IconButton { Layout.leftMargin: 6; size: 22; iconSize: 15; icon: "content_copy"; onClicked: view.copyRequested(view.message.text || "") }
            UiText { text: view.message.timestamp || ""; small: true; muted: true }
        }
    }

    HoverHandler { id: hover }
}
