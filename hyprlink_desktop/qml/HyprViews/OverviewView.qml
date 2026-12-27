import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Page {
    id: root
    title: "Overview"

    readonly property var phone: Api.phone
    readonly property bool hasPaired: Api.devices.length > 0
    readonly property bool cableOnly: !hasPaired && Boolean(phone.adb_connected)
    readonly property bool pairing: Api.pairingSession !== null
    readonly property bool wide: width > 640

    // Kept here so that a new notification does not swallow a half-written reply
    property string replyRef: ""
    property string replyDraft: ""

    function showScreen(extra) {
        Api.runAction(extra ? "scrcpy_app" : "scrcpy", extra || {}, function(res) {
            if (res && res.adb_missing) adbPanel.start();
        });
    }
    function sendReply() {
        const text = replyDraft.trim();
        if (text) Api.runAction("notification_reply", { ref: replyRef, text: text });
        replyRef = "";
        replyDraft = "";
    }

    actions: IconButton { icon: "refresh"; hint: "Check the phone again"; onClicked: Api.refreshState(true) }

    AdbPanel { id: adbPanel }

    // ---- things to decide -------------------------------------------------------
    Banner {
        visible: !Api.daemon.running
        urgent: true
        icon: "link_off"
        title: "HyprLink is switched off"
        text: "Your phone cannot reach this PC."
        Button { text: "Switch on"; primary: true; onClicked: Api.runAction("daemon_start") }
    }
    Repeater {
        model: Api.pendingPairs
        delegate: Rectangle {
            id: request
            required property var modelData
            Layout.fillWidth: true
            implicitHeight: requestRow.implicitHeight + 36
            radius: Theme.radiusOuter
            color: Theme.primary
            RowLayout {
                id: requestRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 24; rightMargin: 20 }
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    UiText { Layout.fillWidth: true; text: (request.modelData.name || request.modelData.device_name || "A phone") + " wants to pair"; strong: true; size: 16; color: Theme.textOnPrimary }
                    UiText { Layout.fillWidth: true; text: "Only allow it if the phone shows the same code."; size: 14; color: Theme.textOnPrimary; wrapMode: Text.WordWrap }
                }
                UiText { Layout.rightMargin: 12; text: request.modelData.code || ""; title: true; size: 28; color: Theme.textOnPrimary }
                Button { text: "Deny"; base: Theme.alpha(Theme.textOnPrimary, 0.16); ink: Theme.textOnPrimary; onClicked: Api.runAction("pair_deny", { id: request.modelData.request_id }) }
                Button { text: "Allow"; base: Theme.textOnPrimary; ink: Theme.primary; onClicked: Api.runAction("pair_approve", { id: request.modelData.request_id }) }
            }
        }
    }
    Banner {
        visible: Api.update.show_banner === true
        urgent: Api.update.important === true
        icon: "system_update"
        title: "HyprLink " + (Api.update.latest || "") + " is available"
        text: Api.update.important
            ? "Pairing changes with this version. Update the phone app too, to " + (Api.update.min_app_version || Api.update.latest) + " or newer."
            : "You have " + (Api.update.current || Api.appVersion) + ". Your package manager installs the update."
        Button { text: "View"; primary: true; onClicked: Api.openUpdatePage() }
        Button { text: "Later"; base: "transparent"; onClicked: Api.runAction("update_later") }
        IconButton { visible: Api.update.ignorable === true; icon: "close"; hint: "Ignore this version"; onClicked: Api.runAction("update_ignore") }
    }
    Banner {
        readonly property var shell: Api.update.shell || ({})
        visible: shell.show_banner === true
        icon: "system_update"
        title: "Dotfiles " + (shell.latest || "") + " are available"
        text: "You have " + (shell.current || "") + ". Get them with git pull in the folder of hyprlink-shell, then run stow_all.sh again."
        Button { text: "View"; primary: true; onClicked: Api.openUpdatePage(Api.update.shell) }
        Button { text: "Later"; base: "transparent"; onClicked: Api.runAction("update_later", { part: "shell" }) }
        IconButton { icon: "close"; hint: "Ignore this version"; onClicked: Api.runAction("update_ignore", { part: "shell" }) }
    }
    Repeater {
        model: Api.appCompat
        delegate: Banner {
            required property var modelData
            urgent: true
            icon: "smartphone"
            title: "The app on " + modelData.name + " is too old"
            text: "It runs version " + modelData.app_version + ", this PC needs " + modelData.min_app_version + " or newer."
        }
    }
    Banner {
        visible: Api.settings.uinput_ready === false
        icon: "mouse"
        title: "Trackpad and keyboard are not set up yet"
        text: "HyprLink needs permission to act as a mouse and keyboard. You do not have to log out."
        Button { text: "Allow"; primary: true; onClicked: Api.runAction("setup_uinput") }
    }

    // ---- no phone yet --------------------------------------------------------------
    Rectangle {
        visible: !root.hasPaired && !root.cableOnly
        Layout.fillWidth: true
        implicitHeight: welcome.implicitHeight + 64
        radius: Theme.radiusOuter
        color: Theme.container

        ColumnLayout {
            id: welcome
            anchors.centerIn: parent
            width: Math.min(420, parent.width - 48)
            spacing: 14

            Rectangle {
                visible: !root.pairing
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: 96
                implicitHeight: 72
                radius: 36
                color: Theme.primaryContainer
                Icon { anchors.centerIn: parent; icon: "smartphone"; size: 34; color: Theme.textOnPrimaryContainer }
            }
            UiText {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: "Connect your phone"
                title: true
                size: 24
            }
            UiText {
                visible: !root.pairing
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                muted: true
                text: "Install HyprLink on your Android phone, then scan the QR code with it. Phone and PC have to be in the same network."
            }
            Button {
                visible: !root.pairing
                Layout.alignment: Qt.AlignHCenter
                Layout.topMargin: 6
                implicitHeight: 52
                text: "Show QR code"
                icon: "qr_code"
                primary: true
                onClicked: Api.runAction("pair_start")
            }
            PairPanel { visible: root.pairing; Layout.fillWidth: true }
        }
    }

    // ---- the phone -----------------------------------------------------------------
    Rectangle {
        visible: root.hasPaired || root.cableOnly
        Layout.fillWidth: true
        implicitHeight: phoneRow.implicitHeight + 34
        radius: Theme.radiusOuter
        color: Theme.primaryContainer

        RowLayout {
            id: phoneRow
            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 24; rightMargin: 16 }
            spacing: 4

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                UiText { Layout.fillWidth: true; text: root.phone.name || "Phone"; title: true; size: 22; color: Theme.textOnPrimaryContainer }
                UiText {
                    Layout.fillWidth: true
                    size: 16
                    color: Theme.textOnPrimaryContainer
                    text: root.cableOnly ? "Not paired yet"
                        : !root.phone.connected ? "Not connected"
                        : root.phone.battery < 0 ? "Connected"
                        : root.phone.battery + "% battery" + (root.phone.charging ? ", charging" : "")
                }
            }

            component PhoneAction: ActionTile {
                Layout.fillWidth: false
                Layout.preferredWidth: 80
                shapeWidth: 70
                base: Theme.surface
                ink: Theme.text
                labelColor: Theme.textOnPrimaryContainer
            }
            PhoneAction { icon: "upload_file"; label: "Send file"; enabled: root.hasPaired; onClicked: Api.openFilePickerRequested() }
            PhoneAction { icon: "content_paste_go"; label: "Clipboard"; enabled: root.hasPaired; onClicked: Api.runAction("send_clipboard") }
            PhoneAction { icon: "screen_share"; label: "Screen"; onClicked: root.showScreen() }
            PhoneAction { icon: "notifications_active"; label: "Ring"; enabled: root.hasPaired; onClicked: Api.runAction("ring_phone") }
        }
    }

    GridLayout {
        visible: root.hasPaired || root.cableOnly
        Layout.fillWidth: true
        columns: root.wide ? 2 : 1
        columnSpacing: 20
        rowSpacing: 8

        // ---- notifications ------------------------------------------------------------
        ColumnLayout {
            visible: root.hasPaired
            Layout.fillWidth: true
            Layout.preferredWidth: 6
            Layout.alignment: Qt.AlignTop
            spacing: 8

            Heading {
                title: "From your phone"
                IconButton { visible: Api.notifications.length > 0; size: 34; icon: "delete_sweep"; hint: "Clear the list"; onClicked: Api.runAction("clear_notifications") }
                IconButton {
                    readonly property bool on: Boolean(Api.settings.phone_notifications)
                    size: 34
                    icon: on ? "notifications" : "notifications_off"
                    hint: on ? "Mute the phone's notifications on this PC" : "Show the phone's notifications on this PC"
                    onClicked: Api.runAction("set_phone_notifications", { enabled: !on })
                }
            }
            Group {
                GroupBox {
                    visible: Api.notifications.length === 0
                    UiText {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        muted: true
                        size: 14
                        text: Api.settings.phone_notifications ? "New messages from your phone show up here." : "Notifications from your phone are muted."
                    }
                }
                Repeater {
                    model: Api.notifications.slice(0, 6)
                    delegate: GroupRow {
                        id: note
                        required property var modelData
                        readonly property string code: modelData.otp || ""
                        readonly property bool replying: root.replyRef !== "" && root.replyRef === modelData.ref
                        implicitHeight: noteColumn.implicitHeight + 24

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.showScreen({ package: note.modelData.package || "", app_name: note.modelData.app_name || "" })
                        }
                        ColumnLayout {
                            id: noteColumn
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 18; rightMargin: 10 }
                            spacing: 10
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    UiText {
                                        Layout.fillWidth: true
                                        text: note.code || note.modelData.title || note.modelData.app_name || "Phone"
                                        size: note.code ? 22 : 16
                                    }
                                    UiText {
                                        Layout.fillWidth: true
                                        text: note.code ? "Code from " + (note.modelData.app_name || "your phone") : note.modelData.text || ""
                                        visible: text !== ""
                                        size: 14
                                        muted: true
                                        wrapMode: Text.WordWrap
                                        maximumLineCount: 2
                                    }
                                    UiText {
                                        Layout.fillWidth: true
                                        text: [note.code ? "" : note.modelData.app_name, Api.devices.length > 1 ? note.modelData.device_name : "", note.modelData.time].filter(Boolean).join(", ")
                                        small: true
                                        color: Theme.outline
                                    }
                                }
                                Button { visible: note.code !== ""; text: "Copy"; primary: true; onClicked: Api.runAction("copy_code", { ref: note.modelData.ref }) }
                                Button { visible: note.code === "" && Boolean(note.modelData.can_reply) && !note.replying; text: "Reply"; onClicked: { root.replyDraft = ""; root.replyRef = note.modelData.ref; } }
                                IconButton { icon: "close"; size: 34; hint: "Dismiss, also on the phone"; onClicked: Api.runAction("notification_dismiss", { ref: note.modelData.ref || note.modelData.key }) }
                            }
                            RowLayout {
                                visible: note.replying
                                Layout.fillWidth: true
                                Layout.bottomMargin: 2
                                spacing: 6
                                TextField {
                                    id: replyField
                                    Layout.fillWidth: true
                                    placeholder: "Your reply"
                                    onEdited: (value) => root.replyDraft = value
                                    onAccepted: root.sendReply()
                                    onCancelled: root.replyRef = ""
                                    onVisibleChanged: if (visible) { text = root.replyDraft; focusInput(); }
                                }
                                IconButton { icon: "send"; active: true; size: 46; iconSize: 22; onClicked: root.sendReply() }
                            }
                        }
                    }
                }
            }
        }

        // ---- paired phones -----------------------------------------------------------------
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 5
            Layout.alignment: Qt.AlignTop
            spacing: 8

            Heading { title: "Paired" }
            Group {
                Repeater {
                    model: Api.devices
                    delegate: ListItem {
                        id: device
                        required property var modelData
                        readonly property bool softwareKey: String(modelData.vault_key_hw || "").toLowerCase() === "software"
                        title: modelData.name || "Android phone"
                        titleSize: 16
                        subtitle: (modelData.vault_unlocked ? "Unlocked for private things" : "Paired phone") + (softwareKey ? ", key without hardware protection" : "")
                        subtitleLines: 2
                        IconButton { icon: "delete_outline"; danger: true; iconSize: 24; hint: "Unpair this phone and end its sessions"; onClicked: Api.runAction("device_revoke", { id: device.modelData.device_id }) }
                    }
                }
                ListItem {
                    title: "Certificate"
                    titleSize: 16
                    subtitle: Api.daemon.fingerprint || "Created when HyprLink is switched on"
                    IconButton { visible: Boolean(Api.daemon.fingerprint); icon: "content_copy"; iconSize: 20; hint: "Copy the whole fingerprint"; onClicked: Api.runAction("copy_text", { text: Api.daemon.fingerprint }) }
                }
                ListItem {
                    visible: root.phone.adb_installed !== false
                    title: "Phone screen"
                    titleSize: 16
                    subtitle: root.phone.adb_connected ? "Ready" : "Needs wireless debugging"
                    Button { visible: !root.phone.adb_connected; text: "Set up"; onClicked: adbPanel.start() }
                }
                GroupBox {
                    visible: root.pairing
                    PairPanel { Layout.fillWidth: true }
                }
            }
            Button {
                visible: !root.pairing
                Layout.fillWidth: true
                Layout.topMargin: 4
                implicitHeight: 52
                text: root.hasPaired ? "Pair another phone" : "Pair this phone"
                icon: "qr_code"
                primary: !root.hasPaired
                onClicked: Api.runAction("pair_start")
            }
        }
    }
}
