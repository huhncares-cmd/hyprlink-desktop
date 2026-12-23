import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import HyprCore
import HyprUi

Flickable {
    id: root
    contentWidth: width
    contentHeight: mainCol.implicitHeight + 32
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    property bool showAdbPair: false
    readonly property bool hasPaired: Api.devices && Api.devices.length > 0
    readonly property bool hasAdbOnly: !hasPaired && Boolean(Api.phone.adb_connected)

    function openAdbPairPanel() {
        root.showAdbPair = true;
        Api.discoverAdbPairing(function(list) {
            if (list && list.length > 0 && !adbAddrInput.text.trim()) {
                adbAddrInput.text = list[0].address;
            }
        });
    }

    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    ColumnLayout {
        id: mainCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
        spacing: 14

        // ---- Page header --------------------------------------------------
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            ColumnLayout {
                spacing: 2
                Text {
                    text: "Overview"
                    font.family: Theme.fontSans
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Text {
                    text: Api.daemon.running
                        ? ("Bridge listening on :" + Api.daemon.port + (Api.daemon.ips && Api.daemon.ips.length > 0 ? "  ·  " + Api.daemon.ips[0] : ""))
                        : "Background daemon is stopped"
                    font.family: Theme.fontSans
                    font.pixelSize: 12
                    color: Theme.textMuted
                }
            }

            Item { Layout.fillWidth: true }

            StudioButton {
                visible: !Api.daemon.running
                text: "Start Daemon"
                icon: "󰐊"
                primary: true
                compact: true
                onClicked: Api.runAction("daemon_start")
            }

            StudioIconBtn {
                icon: "󰑐"
                tooltip: "Refresh"
                onClicked: Api.refreshState(true)
            }
        }

        // ---- Update available Banner ---------------------------------------
        StudioCard {
            visible: Api.update.show_banner === true
            Layout.fillWidth: true
            implicitHeight: updRow.implicitHeight + 22
            color: Theme.alpha(Api.update.important ? Theme.warning : Theme.accent, 0.11)
            border.color: Theme.alpha(Api.update.important ? Theme.warning : Theme.accent, 0.5)

            RowLayout {
                id: updRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                spacing: 12

                Text {
                    text: "󰚰"
                    font.family: Theme.fontMono
                    font.pixelSize: 18
                    color: Api.update.important ? Theme.warning : Theme.accent
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: "Update available: v" + (Api.update.latest || "")
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        text: Api.update.important
                              ? "Important: this release changes pairing compatibility. Update HyprLink Desktop and the phone app together (app ≥ v" + (Api.update.min_app_version || Api.update.latest) + ")."
                              : "You are running v" + (Api.update.current || Api.appVersion) + ". Update via your package manager (e.g. AUR)."
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textSecondary
                        wrapMode: Text.WordWrap
                    }
                }
                StudioButton {
                    text: "View"
                    icon: "󰏌"
                    primary: true
                    compact: true
                    onClicked: Api.openUpdatePage()
                }
                StudioButton {
                    text: "Later"
                    compact: true
                    subtle: true
                    onClicked: Api.runAction("update_later")
                }
                StudioButton {
                    visible: Api.update.ignorable === true
                    text: "Ignore this version"
                    compact: true
                    subtle: true
                    onClicked: Api.runAction("update_ignore")
                }
            }
        }

        // ---- Phone app too old Banner --------------------------------------
        StudioCard {
            visible: Api.appCompat.length > 0
            Layout.fillWidth: true
            implicitHeight: compatCol.implicitHeight + 22
            color: Theme.alpha(Theme.warning, 0.11)
            border.color: Theme.alpha(Theme.warning, 0.5)

            ColumnLayout {
                id: compatCol
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: "󰀦  Phone app needs an update"
                    font.family: Theme.fontSans
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Repeater {
                    model: Api.appCompat
                    delegate: Text {
                        required property var modelData
                        Layout.fillWidth: true
                        text: modelData.name + " runs HyprLink v" + modelData.app_version
                              + " — this desktop needs v" + modelData.min_app_version + " or newer."
                        textFormat: Text.PlainText
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textSecondary
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }

        // ---- Missing /dev/uinput Permission Banner ------------------------
        StudioCard {
            visible: Api.settings.uinput_ready === false
            Layout.fillWidth: true
            implicitHeight: uiRow.implicitHeight + 22
            color: Theme.alpha(Theme.warning, 0.11)
            border.color: Theme.alpha(Theme.warning, 0.5)

            RowLayout {
                id: uiRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                spacing: 12

                Text {
                    text: "󰌌"
                    font.family: Theme.fontMono
                    font.pixelSize: 18
                    color: Theme.warning
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: "Virtual Mouse & Keyboard Disabled"
                        font.family: Theme.fontSans
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "/dev/uinput is not writable — installs a systemd uaccess rule (no logout required)."
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        color: Theme.textSecondary
                        wrapMode: Text.WordWrap
                    }
                }
                StudioButton {
                    text: "Enable Input"
                    icon: "󰌋"
                    primary: true
                    compact: true
                    onClicked: Api.runAction("setup_uinput")
                }
            }
        }

        // ---- Pending Pairing Banner ---------------------------------------
        Repeater {
            model: Api.pendingPairs
            delegate: StudioCard {
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: pairRow.implicitHeight + 24
                accentBorder: true
                color: Theme.alpha(Theme.accent, 0.1)

                RowLayout {
                    id: pairRow
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 14 }
                    spacing: 12

                    Rectangle {
                        Layout.preferredWidth: 38
                        Layout.preferredHeight: 38
                        radius: 10
                        color: Theme.alpha(Theme.accent, 0.22)
                        Text {
                            anchors.centerIn: parent
                            text: "󰌋"
                            font.family: Theme.fontMono
                            font.pixelSize: 18
                            color: Theme.accent
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            text: (modelData.name || modelData.device_name || "Phone") + " wants to pair"
                            textFormat: Text.PlainText
                            font.family: Theme.fontSans
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Text {
                            text: "Verify code on your phone:  " + (modelData.code || "------")
                            textFormat: Text.PlainText
                            font.family: Theme.fontMono
                            font.pixelSize: 13
                            font.weight: Font.Bold
                            color: Theme.accent
                        }
                    }

                    StudioButton {
                        text: "Deny"
                        danger: true
                        compact: true
                        onClicked: Api.runAction("pair_deny", { id: modelData.request_id })
                    }
                    StudioButton {
                        text: "Approve"
                        primary: true
                        compact: true
                        onClicked: Api.runAction("pair_approve", { id: modelData.request_id })
                    }
                }
            }
        }

        // ---- Unpaired Empty State (no paired device & no ADB) -------------
        StudioCard {
            visible: !root.hasPaired && !root.hasAdbOnly
            Layout.fillWidth: true
            implicitHeight: emptyPairCol.implicitHeight + 44

            ColumnLayout {
                id: emptyPairCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 22 }
                spacing: 12

                Rectangle {
                    Layout.alignment: Qt.AlignHCenter
                    width: 52; height: 52; radius: 16
                    color: Theme.alpha(Theme.accent, 0.16)
                    border.width: 1
                    border.color: Theme.alpha(Theme.accent, 0.45)
                    Text {
                        anchors.centerIn: parent
                        text: "󰄜"
                        font.family: Theme.fontMono
                        font.pixelSize: 26
                        color: Theme.accent
                    }
                }

                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "No Phone Paired"
                    font.family: Theme.fontSans
                    font.pixelSize: 18
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }

                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "Pair your Android phone with a single-use QR code to enable clipboard sync, file transfers, live screen, notifications, and remote controls."
                    font.family: Theme.fontSans
                    font.pixelSize: 12
                    color: Theme.textSecondary
                    wrapMode: Text.WordWrap
                    lineHeight: 1.35
                }

                // Inline QR code once activated
                Rectangle {
                    visible: Api.pairingSession !== null && Api.pairingSession !== undefined
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 4
                    width: 224; height: 224
                    radius: 12
                    color: "#ffffff"
                    Image {
                        anchors { fill: parent; margins: 10 }
                        source: (Api.pairingSession && Api.pairingSession.qr_svg_data_uri) ? Api.pairingSession.qr_svg_data_uri : ""
                        sourceSize.width: 256
                        sourceSize.height: 256
                        fillMode: Image.PreserveAspectFit
                        smooth: false
                    }
                }

                Text {
                    visible: Api.pairingSession !== null && Api.pairingSession !== undefined
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "Scan in HyprLink Android · single-use · expires in " + ((Api.pairingSession && Api.pairingSession.expires_in) ? Api.pairingSession.expires_in : 0) + "s"
                    font.family: Theme.fontMono
                    font.pixelSize: 11
                    color: Theme.textMuted
                }

                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 4
                    spacing: 8
                    StudioButton {
                        text: Api.pairingSession ? "Hide QR" : "Pair Phone (QR)"
                        icon: "󰐲"
                        primary: !Api.pairingSession
                        onClicked: Api.runAction(Api.pairingSession ? "pair_cancel" : "pair_start")
                    }
                    StudioButton {
                        visible: Api.pairingSession !== null && Api.pairingSession !== undefined
                        text: "Copy Code"
                        icon: "󰆏"
                        onClicked: Api.runAction("copy_text", { text: (Api.pairingSession && Api.pairingSession.uri) ? Api.pairingSession.uri : "" })
                    }
                    StudioButton {
                        visible: Api.pairingSession !== null && Api.pairingSession !== undefined
                        text: "Refresh"
                        icon: "󰑐"
                        onClicked: Api.runAction("pair_start")
                    }
                }
            }
        }

        // ---- Hero Phone Card + 4 Quick Actions (visible when paired OR ADB connected) ----
        StudioCard {
            visible: root.hasPaired || root.hasAdbOnly
            Layout.fillWidth: true
            implicitHeight: heroCol.implicitHeight + 28

            ColumnLayout {
                id: heroCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                spacing: 14

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    Rectangle {
                        Layout.preferredWidth: 44
                        Layout.preferredHeight: 44
                        radius: 12
                        color: Api.phone.connected ? Theme.alpha(Theme.accent, 0.16) : Theme.bgElevated
                        border.width: 1
                        border.color: Api.phone.connected ? Theme.alpha(Theme.accent, 0.45) : Theme.borderSubtle

                        Text {
                            anchors.centerIn: parent
                            text: "󰄜"
                            font.family: Theme.fontMono
                            font.pixelSize: 22
                            color: Api.phone.connected ? Theme.accent : Theme.textMuted
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: Api.phone.name || "Smartphone"
                                textFormat: Text.PlainText
                                font.family: Theme.fontSans
                                font.pixelSize: 16
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            Rectangle {
                                width: 8; height: 8; radius: 4
                                color: Api.phone.connected ? Theme.success : Theme.textMuted
                            }
                            Text {
                                Layout.fillWidth: true
                                text: root.hasAdbOnly ? "ADB Only · Not Paired" : (Api.phone.connection_type || "Disconnected")
                                font.family: Theme.fontSans
                                font.pixelSize: 12
                                color: root.hasAdbOnly ? Theme.warning : (Api.phone.connected ? Theme.success : Theme.textMuted)
                                elide: Text.ElideRight
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.hasAdbOnly
                                ? "Mirror Screen works via ADB — pair your phone via QR for full HyprLink features"
                                : (Api.phone.ip ? ("LAN " + Api.phone.ip) : "Open HyprLink on your phone on the same Wi-Fi")
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textMuted
                            elide: Text.ElideRight
                        }
                    }

                    // Prominent Pair button right in hero header when ADB-only
                    StudioButton {
                        visible: root.hasAdbOnly
                        text: Api.pairingSession ? "Hide QR" : "Pair Phone (QR)"
                        icon: "󰐲"
                        primary: !Api.pairingSession
                        compact: true
                        onClicked: Api.runAction(Api.pairingSession ? "pair_cancel" : "pair_start")
                    }

                    // Non-clickable status badge when ADB is already connected
                    Rectangle {
                        visible: Api.phone.adb_installed !== false && Api.phone.adb_connected
                        implicitHeight: 28
                        implicitWidth: adbOkRow.implicitWidth + 18
                        radius: 14
                        color: Theme.alpha(Theme.success, 0.14)
                        border.width: 1
                        border.color: Theme.alpha(Theme.success, 0.4)

                        RowLayout {
                            id: adbOkRow
                            anchors.centerIn: parent
                            spacing: 5
                            Text {
                                text: "󰄬"
                                font.family: Theme.fontMono
                                font.pixelSize: 12
                                color: Theme.success
                            }
                            Text {
                                text: "ADB Ready"
                                font.family: Theme.fontSans
                                font.pixelSize: 12
                                font.weight: Font.Medium
                                color: Theme.success
                            }
                        }
                    }

                    // Clickable Pair ADB button only when ADB is not connected
                    StudioChip {
                        visible: Api.phone.adb_installed !== false && !Api.phone.adb_connected
                        icon: "󰌷"
                        text: "Pair ADB"
                        active: root.showAdbPair
                        onClicked: {
                            if (root.showAdbPair) root.showAdbPair = false;
                            else root.openAdbPairPanel();
                        }
                    }

                    // Battery Pill
                    Rectangle {
                        visible: Api.phone.battery >= 0
                        implicitHeight: 28
                        implicitWidth: batRow.implicitWidth + 18
                        radius: 14
                        color: Theme.bgElevated
                        border.width: 1
                        border.color: Theme.borderSubtle

                        RowLayout {
                            id: batRow
                            anchors.centerIn: parent
                            spacing: 6
                            Text {
                                text: Api.phone.charging ? "󰂄" : (Api.phone.battery <= 20 ? "󰁺" : "󰁹")
                                font.family: Theme.fontMono
                                font.pixelSize: 13
                                color: Api.phone.charging ? Theme.success : (Api.phone.battery <= 20 ? Theme.danger : Theme.accent)
                            }
                            Text {
                                text: Api.phone.battery + "%"
                                font.family: Theme.fontMono
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                        }
                    }
                }

                // 4 Quick Action tiles
                GridLayout {
                    Layout.fillWidth: true
                    columns: 4
                    columnSpacing: 8
                    rowSpacing: 8

                    component QuickTile: Rectangle {
                        id: tile
                        property string icon: ""
                        property string label: ""
                        property bool tileEnabled: true
                        property string disabledHint: ""
                        signal clicked()

                        Layout.fillWidth: true
                        implicitHeight: 58
                        radius: Theme.radiusSm
                        opacity: tileEnabled ? 1.0 : 0.42
                        color: (tileEnabled && tMa.containsMouse) ? Theme.bgHover : Theme.bgElevated
                        border.width: 1
                        border.color: (tileEnabled && tMa.containsMouse) ? Theme.borderFocus : Theme.borderSubtle
                        Behavior on color { ColorAnimation { duration: 110 } }

                        ColumnLayout {
                            anchors.centerIn: parent
                            spacing: 3
                            Text {
                                Layout.alignment: Qt.AlignHCenter
                                text: tile.icon
                                font.family: Theme.fontMono
                                font.pixelSize: 17
                                color: tile.tileEnabled ? Theme.accent : Theme.textMuted
                            }
                            Text {
                                Layout.alignment: Qt.AlignHCenter
                                text: tile.label
                                font.family: Theme.fontSans
                                font.pixelSize: 11
                                font.weight: Font.Medium
                                color: tile.tileEnabled ? Theme.textPrimary : Theme.textMuted
                            }
                            Text {
                                visible: !tile.tileEnabled && tile.disabledHint !== ""
                                Layout.alignment: Qt.AlignHCenter
                                text: tile.disabledHint
                                font.family: Theme.fontSans
                                font.pixelSize: 9
                                color: Theme.warning
                            }
                        }
                        MouseArea {
                            id: tMa
                            anchors.fill: parent
                            enabled: tile.tileEnabled
                            hoverEnabled: true
                            cursorShape: tile.tileEnabled ? Qt.PointingHandCursor : Qt.ForbiddenCursor
                            onClicked: tile.clicked()
                        }
                    }

                    QuickTile {
                        icon: "󰁦"; label: "Send File"
                        tileEnabled: root.hasPaired
                        disabledHint: "Pairing required"
                        onClicked: Api.openFilePickerRequested()
                    }
                    QuickTile {
                        icon: "󰅍"; label: "Send Clipboard"
                        tileEnabled: root.hasPaired
                        disabledHint: "Pairing required"
                        onClicked: Api.runAction("send_clipboard")
                    }
                    QuickTile {
                        icon: "󰍹"
                        label: Api.phone.adb_connected ? "Mirror Screen" : "Mirror (ADB)"
                        tileEnabled: root.hasPaired || root.hasAdbOnly
                        onClicked: Api.runAction("scrcpy", {}, function(res) {
                            if (res && res.adb_missing) root.openAdbPairPanel();
                        })
                    }
                    QuickTile {
                        icon: "󰂞"; label: "Ring Phone"
                        tileEnabled: root.hasPaired
                        disabledHint: "Pairing required"
                        onClicked: Api.runAction("ring_phone")
                    }
                }

                // Inline QR drawer inside Hero card when ADB-only and user clicks Pair Phone (QR)
                Rectangle {
                    visible: root.hasAdbOnly && Api.pairingSession !== null && Api.pairingSession !== undefined
                    Layout.fillWidth: true
                    implicitHeight: adbQrRow.implicitHeight + 20
                    radius: Theme.radiusSm
                    color: Theme.bgElevated
                    border.width: 1
                    border.color: Theme.alpha(Theme.accent, 0.45)

                    RowLayout {
                        id: adbQrRow
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 14

                        Rectangle {
                            width: 196; height: 196; radius: 10; color: "#ffffff"
                            Image {
                                anchors { fill: parent; margins: 8 }
                                source: (Api.pairingSession && Api.pairingSession.qr_svg_data_uri) ? Api.pairingSession.qr_svg_data_uri : ""
                                sourceSize.width: 256
                                sourceSize.height: 256
                                fillMode: Image.PreserveAspectFit
                                smooth: false
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: "Scan QR Code in HyprLink Android"
                                font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.DemiBold; color: Theme.textPrimary
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Single-use pairing token · pins TLS certificate · expires in " + ((Api.pairingSession && Api.pairingSession.expires_in) ? Api.pairingSession.expires_in : 0) + "s"
                                font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textSecondary
                                wrapMode: Text.WordWrap
                            }
                            RowLayout {
                                spacing: 6
                                StudioButton {
                                    text: "Copy Code"
                                    icon: "󰆏"
                                    compact: true
                                    onClicked: Api.runAction("copy_text", { text: (Api.pairingSession && Api.pairingSession.uri) ? Api.pairingSession.uri : "" })
                                }
                                StudioButton {
                                    text: "Refresh"
                                    icon: "󰑐"
                                    compact: true
                                    onClicked: Api.runAction("pair_start")
                                }
                            }
                        }
                    }
                }

                // Inline Wireless ADB Pairing drawer
                Rectangle {
                    visible: root.showAdbPair
                    Layout.fillWidth: true
                    implicitHeight: adbCol.implicitHeight + 22
                    radius: Theme.radiusSm
                    color: Theme.bgElevated
                    border.width: 1
                    border.color: Theme.alpha(Theme.accent, 0.45)

                    ColumnLayout {
                        id: adbCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                text: "󰌷"
                                font.family: Theme.fontMono; font.pixelSize: 14; color: Theme.accent
                            }
                            Text {
                                Layout.fillWidth: true
                                text: Api.phone.adb_connected ? "Wireless ADB Connected" : "Pair Wireless ADB (for Mirror Screen)"
                                font.family: Theme.fontSans; font.pixelSize: 13; font.weight: Font.DemiBold; color: Theme.textPrimary
                            }
                            StudioButton {
                                text: Api.adbDiscovering ? "Scanning…" : "Scan"
                                icon: "󰑐"
                                compact: true
                                enabled: !Api.adbDiscovering
                                onClicked: root.openAdbPairPanel()
                            }
                            StudioIconBtn {
                                icon: "󰅖"
                                size: 24; iconSize: 12
                                onClicked: root.showAdbPair = false
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: "On Android: Developer options → Wireless debugging → Pair device with pairing code (or plug in once via USB and tap Always allow)."
                            font.family: Theme.fontSans; font.pixelSize: 11; color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }

                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            visible: Api.adbPairingServices && Api.adbPairingServices.length > 0
                            Repeater {
                                model: Api.adbPairingServices
                                delegate: StudioChip {
                                    required property var modelData
                                    icon: "󰄜"
                                    text: modelData.address
                                    active: adbAddrInput.text.trim() === modelData.address
                                    onClicked: adbAddrInput.text = modelData.address
                                }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            StudioInput {
                                id: adbAddrInput
                                Layout.fillWidth: true
                                mono: true
                                placeholder: "IP:Port (e.g. 192.168.1.42:37123)"
                            }
                            StudioInput {
                                id: adbCodeInput
                                Layout.preferredWidth: 130
                                mono: true
                                placeholder: "6-digit code"
                                onAccepted: {
                                    if (adbAddrInput.text.trim() && adbCodeInput.text.trim()) {
                                        Api.runAction("adb_pair", { host_port: adbAddrInput.text.trim(), code: adbCodeInput.text.trim() }, function(r) {
                                            if (r && r.ok) {
                                                adbCodeInput.text = "";
                                                root.showAdbPair = false;
                                            }
                                        });
                                    }
                                }
                            }
                            StudioButton {
                                text: "Pair"
                                icon: "󰄬"
                                primary: true
                                compact: true
                                enabled: adbAddrInput.text.trim().length > 0 && adbCodeInput.text.trim().length >= 6
                                onClicked: Api.runAction("adb_pair", { host_port: adbAddrInput.text.trim(), code: adbCodeInput.text.trim() }, function(r) {
                                    if (r && r.ok) {
                                        adbCodeInput.text = "";
                                        root.showAdbPair = false;
                                    }
                                })
                            }
                        }
                    }
                }
            }
        }

        // ---- Two-column lower section: Notifications + Paired Devices (only when paired) -----
        RowLayout {
            visible: root.hasPaired
            Layout.fillWidth: true
            spacing: 14
            Layout.alignment: Qt.AlignTop

            // Left: Recent Phone Notifications
            StudioCard {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                Layout.alignment: Qt.AlignTop
                implicitHeight: notifCol.implicitHeight + 24

                ColumnLayout {
                    id: notifCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Text {
                            text: Api.settings.phone_notifications ? "󰂚" : "󰂛"
                            font.family: Theme.fontMono
                            font.pixelSize: 14
                            color: Api.settings.phone_notifications ? Theme.accent : Theme.warning
                        }
                        Text {
                            Layout.fillWidth: true
                            text: Api.settings.phone_notifications ? "Recent Phone Notifications" : "Phone Notifications (Muted)"
                            font.family: Theme.fontSans
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                            elide: Text.ElideRight
                        }
                        StudioIconBtn {
                            visible: Api.notifications.length > 0
                            icon: "󰎟"
                            size: 24
                            iconSize: 12
                            danger: true
                            tooltip: "Clear notifications"
                            onClicked: Api.runAction("clear_notifications")
                        }
                        StudioSwitch {
                            checked: Boolean(Api.settings.phone_notifications)
                            onToggled: (v) => Api.runAction("set_phone_notifications", { enabled: v })
                        }
                    }

                    Text {
                        visible: Api.notifications.length === 0
                        Layout.fillWidth: true
                        Layout.topMargin: 8
                        Layout.bottomMargin: 8
                        text: "No recent phone notifications.\nClick a notification here to open its app via scrcpy."
                        font.family: Theme.fontSans
                        font.pixelSize: 12
                        color: Theme.textMuted
                        wrapMode: Text.WordWrap
                    }

                    Repeater {
                        model: Api.notifications.slice(0, 6)
                        delegate: Rectangle {
                            id: nCard
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: nInner.implicitHeight + 14
                            radius: Theme.radiusSm
                            color: nMa.containsMouse ? Theme.bgHover : Theme.bgElevated
                            border.width: 1
                            border.color: Theme.alpha(Theme.borderSubtle, 0.7)
                            Behavior on color { ColorAnimation { duration: 100 } }

                            ColumnLayout {
                                id: nInner
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 8 }
                                spacing: 2
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: nCard.modelData.app_name || nCard.modelData.app || "Phone"
                                        textFormat: Text.PlainText
                                        font.family: Theme.fontSans
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                        color: Theme.accent
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        // Source phone, so notifications from several paired devices stay apart.
                                        visible: text !== ""
                                        text: nCard.modelData.device_name || ""
                                        textFormat: Text.PlainText
                                        font.family: Theme.fontSans
                                        font.pixelSize: 10
                                        color: Theme.textMuted
                                        elide: Text.ElideRight
                                        Layout.maximumWidth: 110
                                    }
                                    Text {
                                        text: nCard.modelData.time || ""
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        color: Theme.textMuted
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: text !== ""
                                    text: nCard.modelData.title || ""
                                    textFormat: Text.PlainText
                                    font.family: Theme.fontSans
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                    color: Theme.textPrimary
                                    elide: Text.ElideRight
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: text !== ""
                                    text: nCard.modelData.text || ""
                                    textFormat: Text.PlainText
                                    font.family: Theme.fontSans
                                    font.pixelSize: 11
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                    maximumLineCount: 2
                                    wrapMode: Text.WordWrap
                                }
                            }
                            MouseArea {
                                id: nMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: Api.runAction("scrcpy_app", { package: nCard.modelData.package || "", app_name: nCard.modelData.app_name || "" }, function(res) {
                                    if (res && res.adb_missing) root.openAdbPairPanel();
                                })
                            }
                        }
                    }
                }
            }

            // Right: Paired Devices + TLS Fingerprint
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                Layout.alignment: Qt.AlignTop
                spacing: 12

                StudioCard {
                    Layout.fillWidth: true
                    implicitHeight: devCol.implicitHeight + 24

                    ColumnLayout {
                        id: devCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                text: "󰌾"
                                font.family: Theme.fontMono
                                font.pixelSize: 14
                                color: Theme.accent
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Paired Devices"
                                font.family: Theme.fontSans
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            StudioButton {
                                text: Api.pairingSession ? "Hide QR" : "Pair Phone"
                                icon: "󰐲"
                                primary: !Api.pairingSession
                                compact: true
                                onClicked: Api.runAction(Api.pairingSession ? "pair_cancel" : "pair_start")
                            }
                        }

                        // Compact inline QR pairing box (single-use token + pinned TLS fingerprint)
                        Rectangle {
                            visible: Api.pairingSession !== null && Api.pairingSession !== undefined
                            Layout.fillWidth: true
                            implicitHeight: qrCol.implicitHeight + 20
                            radius: Theme.radiusSm
                            color: Theme.bgElevated
                            border.width: 1
                            border.color: Theme.alpha(Theme.accent, 0.45)

                            ColumnLayout {
                                id: qrCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 8

                                Rectangle {
                                    Layout.alignment: Qt.AlignHCenter
                                    width: 196; height: 196
                                    radius: 10
                                    color: "#ffffff"
                                    Image {
                                        anchors { fill: parent; margins: 8 }
                                        source: (Api.pairingSession && Api.pairingSession.qr_svg_data_uri) ? Api.pairingSession.qr_svg_data_uri : ""
                                        sourceSize.width: 256
                                        sourceSize.height: 256
                                        fillMode: Image.PreserveAspectFit
                                        smooth: false
                                    }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    horizontalAlignment: Text.AlignHCenter
                                    text: "Scan in HyprLink Android · single-use · expires in " + ((Api.pairingSession && Api.pairingSession.expires_in) ? Api.pairingSession.expires_in : 0) + "s"
                                    font.family: Theme.fontSans
                                    font.pixelSize: 11
                                    color: Theme.textSecondary
                                    wrapMode: Text.WordWrap
                                }

                                RowLayout {
                                    Layout.alignment: Qt.AlignHCenter
                                    spacing: 6
                                    StudioButton {
                                        text: "Copy Code"
                                        icon: "󰆏"
                                        compact: true
                                        onClicked: Api.runAction("copy_text", { text: (Api.pairingSession && Api.pairingSession.uri) ? Api.pairingSession.uri : "" })
                                    }
                                    StudioButton {
                                        text: "Refresh"
                                        icon: "󰑐"
                                        compact: true
                                        onClicked: Api.runAction("pair_start")
                                    }
                                }
                            }
                        }

                        Text {
                            visible: Api.devices.length === 0 && !Api.pairingSession
                            Layout.fillWidth: true
                            text: "No paired devices yet. Click Pair Phone to scan a QR code."
                            font.family: Theme.fontSans
                            font.pixelSize: 12
                            color: Theme.textMuted
                            wrapMode: Text.WordWrap
                        }

                        Repeater {
                            model: Api.devices
                            delegate: Rectangle {
                                required property var modelData
                                readonly property string hwTag: {
                                    const v = String(modelData.vault_key_hw || "").toLowerCase();
                                    if (v === "strongbox") return "StrongBox";
                                    if (v === "trusted_environment" || v === "tee") return "TEE";
                                    if (v === "software") return "SW";
                                    return "";
                                }
                                Layout.fillWidth: true
                                implicitHeight: 46
                                radius: Theme.radiusSm
                                color: Theme.bgElevated
                                border.width: 1
                                border.color: Theme.alpha(Theme.borderSubtle, 0.7)

                                RowLayout {
                                    anchors { fill: parent; leftMargin: 10; rightMargin: 6 }
                                    spacing: 8
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 1
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            Text {
                                                text: modelData.name || "Android Device"
                                                textFormat: Text.PlainText
                                                font.family: Theme.fontSans
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                color: Theme.textPrimary
                                                elide: Text.ElideRight
                                            }
                                            Text {
                                                visible: hwTag !== ""
                                                text: hwTag
                                                font.family: Theme.fontMono
                                                font.pixelSize: 9
                                                color: hwTag === "SW" ? Theme.warning : Theme.success
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: (modelData.device_id || "").slice(0, 12) + (modelData.vault_unlocked ? "  ·  Vault open" : "  ·  Vault locked")
                                            font.family: Theme.fontMono
                                            font.pixelSize: 10
                                            color: modelData.vault_unlocked ? Theme.accent : Theme.textMuted
                                        }
                                    }
                                    StudioIconBtn {
                                        icon: "󰆴"
                                        size: 26
                                        iconSize: 13
                                        danger: true
                                        tooltip: "Revoke device & all its sessions immediately"
                                        onClicked: Api.runAction("device_revoke", { id: modelData.device_id })
                                    }
                                }
                            }
                        }
                    }
                }

                StudioCard {
                    Layout.fillWidth: true
                    implicitHeight: tlsCol.implicitHeight + 24

                    ColumnLayout {
                        id: tlsCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                text: "󰒃"
                                font.family: Theme.fontMono
                                font.pixelSize: 14
                                color: Theme.accent
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "TLS Fingerprint (SHA-256)"
                                font.family: Theme.fontSans
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            StudioButton {
                                text: "Copy"
                                icon: "󰆏"
                                compact: true
                                onClicked: Api.runAction("copy_text", { text: Api.daemon.fingerprint || "" })
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: Api.daemon.fingerprint || "Start daemon to generate certificate"
                            font.family: Theme.fontMono
                            font.pixelSize: 11
                            color: Theme.textSecondary
                            wrapMode: Text.WrapAnywhere
                        }
                    }
                }
            }
        }
    }
}
