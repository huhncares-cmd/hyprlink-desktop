import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

Page {
    id: root
    title: I18n.tr("Overview")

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

    actions: IconButton { icon: "refresh"; hint: I18n.tr("Refresh"); onClicked: Api.refreshState(true) }

    AdbPanel { id: adbPanel }

    // ---- things to decide -------------------------------------------------------
    Banner {
        visible: !Api.daemon.running
        urgent: true
        icon: "link_off"
        title: I18n.tr("HyprLink is off")
        text: I18n.tr("Your phone can't connect to this PC")
        Button { text: I18n.tr("Turn on"); primary: true; onClicked: Api.runAction("daemon_start") }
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
                    UiText { Layout.fillWidth: true; readonly property var who: ({ name: request.modelData.name || request.modelData.device_name || I18n.tr("A phone") }); text: request.modelData.renews ? I18n.tr("{name} wants to unlock with a new key", who) : I18n.tr("{name} wants to pair", who); strong: true; size: 16; color: Theme.textOnPrimary; wrapMode: Text.WordWrap }
                    UiText { Layout.fillWidth: true; text: I18n.tr("Only allow this if your phone shows the same code."); size: 14; color: Theme.textOnPrimary; wrapMode: Text.WordWrap }
                }
                UiText { Layout.rightMargin: 12; text: request.modelData.code || ""; title: true; size: 28; color: Theme.textOnPrimary }
                Button { text: I18n.tr("Deny"); base: Theme.alpha(Theme.textOnPrimary, 0.16); ink: Theme.textOnPrimary; onClicked: Api.runAction("pair_deny", { id: request.modelData.request_id }) }
                Button { text: I18n.tr("Allow"); base: Theme.textOnPrimary; ink: Theme.primary; onClicked: Api.runAction("pair_approve", { id: request.modelData.request_id }) }
            }
        }
    }
    Banner {
        visible: Api.update.show_banner === true
        urgent: Api.update.important === true
        icon: "system_update"
        title: I18n.tr("HyprLink {version} is available", { version: Api.update.latest || "" })
        text: Api.update.important
            ? I18n.tr("This version changes how pairing works. Also update the phone app to {version} or newer.", { version: Api.update.min_app_version || Api.update.latest })
            : I18n.tr("Version {version} is installed. Update it with your package manager.", { version: Api.update.current || Api.appVersion })
        Button { text: I18n.tr("View"); primary: true; onClicked: Api.openUpdatePage() }
        Button { text: I18n.tr("Later"); base: "transparent"; onClicked: Api.runAction("update_later") }
        IconButton { visible: Api.update.ignorable === true; icon: "close"; hint: I18n.tr("Ignore this version"); onClicked: Api.runAction("update_ignore") }
    }
    Banner {
        readonly property var shell: Api.update.shell || ({})
        visible: shell.show_banner === true
        icon: "system_update"
        title: I18n.tr("Dotfiles {version} are available", { version: shell.latest || "" })
        text: I18n.tr("Version {version} is installed. Run git pull in your hyprlink-shell folder, then stow_all.sh.", { version: shell.current || "" })
        Button { text: I18n.tr("View"); primary: true; onClicked: Api.openUpdatePage(Api.update.shell) }
        Button { text: I18n.tr("Later"); base: "transparent"; onClicked: Api.runAction("update_later", { part: "shell" }) }
        IconButton { icon: "close"; hint: I18n.tr("Ignore this version"); onClicked: Api.runAction("update_ignore", { part: "shell" }) }
    }
    Repeater {
        model: Api.appCompat
        delegate: Banner {
            required property var modelData
            urgent: true
            icon: "smartphone"
            title: I18n.tr("The app on {name} is outdated", { name: modelData.name })
            text: I18n.tr("Version {version} is installed, this PC requires {min} or newer.", { version: modelData.app_version, min: modelData.min_app_version })
        }
    }
    Banner {
        visible: Api.settings.uinput_ready === false
        icon: "mouse"
        title: I18n.tr("Set up trackpad and keyboard")
        text: I18n.tr("HyprLink needs permission to control the mouse and keyboard. You don't need to log out.")
        Button { text: I18n.tr("Allow"); primary: true; onClicked: Api.runAction("setup_uinput") }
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
                text: I18n.tr("Connect your phone")
                title: true
                size: 24
            }
            UiText {
                visible: !root.pairing
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                muted: true
                text: I18n.tr("Install HyprLink on your Android phone and scan the QR code. Both devices must be on the same network.")
            }
            Button {
                visible: !root.pairing
                Layout.alignment: Qt.AlignHCenter
                Layout.topMargin: 6
                implicitHeight: 52
                text: I18n.tr("Show QR code")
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
                UiText { Layout.fillWidth: true; text: root.phone.name || I18n.tr("Phone"); title: true; size: 22; color: Theme.textOnPrimaryContainer }
                UiText {
                    Layout.fillWidth: true
                    size: 16
                    color: Theme.textOnPrimaryContainer
                    text: root.cableOnly ? I18n.tr("Not paired")
                        : !root.phone.connected ? I18n.tr("Not connected")
                        : root.phone.battery < 0 ? I18n.tr("Connected")
                        : root.phone.charging ? I18n.tr("{percent} battery, charging", { percent: I18n.percent(root.phone.battery) })
                        : I18n.tr("{percent} battery", { percent: I18n.percent(root.phone.battery) })
                }
            }

            component PhoneAction: ActionTile {
                Layout.fillWidth: false
                Layout.preferredWidth: Math.max(80, labelWidth + 6)
                shapeWidth: 70
                base: Theme.surface
                ink: Theme.text
                labelColor: Theme.textOnPrimaryContainer
            }
            PhoneAction { icon: "upload_file"; label: I18n.tr("Send file"); enabled: root.hasPaired; onClicked: Api.openFilePickerRequested() }
            PhoneAction { icon: "content_paste_go"; label: I18n.tr("Clipboard"); enabled: root.hasPaired; onClicked: Api.runAction("send_clipboard") }
            PhoneAction { icon: "screen_share"; label: I18n.tr("Screen"); onClicked: root.showScreen() }
            PhoneAction { icon: "notifications_active"; label: I18n.tr("Ring"); enabled: root.hasPaired; onClicked: Api.runAction("ring_phone") }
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
                title: I18n.tr("Phone notifications")
                IconButton { visible: Api.notifications.length > 0; size: 34; icon: "delete_sweep"; hint: I18n.tr("Clear all"); onClicked: Api.runAction("clear_notifications") }
                IconButton {
                    readonly property bool on: Boolean(Api.settings.phone_notifications)
                    size: 34
                    icon: on ? "notifications" : "notifications_off"
                    hint: on ? I18n.tr("Mute phone notifications on this PC") : I18n.tr("Show phone notifications on this PC")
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
                        text: Api.settings.phone_notifications ? I18n.tr("Notifications from your phone appear here.") : I18n.tr("Notifications from your phone are muted.")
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
                                        text: note.code || note.modelData.title || note.modelData.app_name || I18n.tr("Phone")
                                        size: note.code ? 22 : 16
                                    }
                                    UiText {
                                        Layout.fillWidth: true
                                        text: note.code ? note.modelData.app_name ? I18n.tr("Code from {app}", { app: note.modelData.app_name }) : I18n.tr("Code from your phone") : note.modelData.text || ""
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
                                Button { visible: note.code !== ""; text: I18n.tr("Copy"); primary: true; onClicked: Api.runAction("copy_code", { ref: note.modelData.ref }) }
                                Button { visible: note.code === "" && Boolean(note.modelData.can_reply) && !note.replying; text: I18n.tr("Reply"); onClicked: { root.replyDraft = ""; root.replyRef = note.modelData.ref; } }
                                IconButton { icon: "close"; size: 34; hint: I18n.tr("Dismiss on both devices"); onClicked: Api.runAction("notification_dismiss", { ref: note.modelData.ref || note.modelData.key }) }
                            }
                            RowLayout {
                                visible: note.replying
                                Layout.fillWidth: true
                                Layout.bottomMargin: 2
                                spacing: 6
                                TextField {
                                    id: replyField
                                    Layout.fillWidth: true
                                    placeholder: I18n.tr("Your reply")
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

            Heading { title: I18n.tr("Paired phones") }
            Group {
                Repeater {
                    model: Api.devices
                    delegate: ListItem {
                        id: device
                        required property var modelData
                        readonly property bool softwareKey: String(modelData.vault_key_hw || "").toLowerCase() === "software"
                        title: modelData.name || I18n.tr("Android phone")
                        titleSize: 16
                        subtitle: [modelData.vault_unlocked ? I18n.tr("Unlocked") : I18n.tr("Paired"), softwareKey ? I18n.tr("key not stored in a security chip") : ""].filter(Boolean).join(", ")
                        subtitleLines: 2
                        IconButton { icon: "delete_outline"; danger: true; iconSize: 24; hint: I18n.tr("Remove phone"); onClicked: Api.runAction("device_revoke", { id: device.modelData.device_id }) }
                    }
                }
                ListItem {
                    title: I18n.tr("PC certificate")
                    titleSize: 16
                    subtitle: Api.daemon.fingerprint ? I18n.tr("Also in the app under About HyprLink") + "\n" + Api.daemon.fingerprint
                        : I18n.tr("Created when you turn on HyprLink")
                    subtitleLines: 2
                    IconButton { visible: Boolean(Api.daemon.fingerprint); icon: "content_copy"; iconSize: 20; hint: I18n.tr("Copy"); onClicked: Api.runAction("copy_text", { text: Api.daemon.fingerprint }) }
                }
                ListItem {
                    visible: root.phone.adb_installed !== false
                    title: I18n.tr("Phone screen")
                    titleSize: 16
                    subtitle: root.phone.adb_connected ? I18n.tr("Ready") : I18n.tr("Not set up")
                    Button { visible: !root.phone.adb_connected; text: I18n.tr("Set up"); onClicked: adbPanel.start() }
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
                text: root.hasPaired ? I18n.tr("Pair another phone") : I18n.tr("Pair this phone")
                icon: "qr_code"
                primary: !root.hasPaired
                onClicked: Api.runAction("pair_start")
            }
        }
    }
}
