import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// Pairs Android's wireless debugging, which the phone's screen needs.
Dialog {
    id: dialog
    title: I18n.tr("Set up phone screen")
    cardWidth: 500

    function start() {
        open();
        scan();
    }
    function scan() {
        Api.discoverAdbPairing(function(list) {
            if (list && list.length > 0 && !address.text.trim()) address.text = list[0].address;
        });
    }
    function pair() {
        if (!address.text.trim() || code.text.trim().length < 6) return;
        Api.runAction("adb_pair", { host_port: address.text.trim(), code: code.text.trim() }, function(r) {
            if (r && r.ok) {
                code.text = "";
                dialog.close();
            }
        });
    }

    UiText {
        Layout.fillWidth: true
        Layout.leftMargin: 6
        Layout.rightMargin: 6
        Layout.bottomMargin: 4
        wrapMode: Text.WordWrap
        muted: true
        size: 14
        text: I18n.tr("On your phone, go to Developer options > Wireless debugging and select “Pair device with pairing code”. Or connect it by USB once and always allow this computer.")
    }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        visible: Api.adbPairingServices.length > 0
        Repeater {
            model: Api.adbPairingServices
            delegate: OptionChip {
                required property var modelData
                icon: "smartphone"
                label: modelData.address
                on: address.text.trim() === modelData.address
                onToggled: address.text = modelData.address
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        TextField { id: address; Layout.fillWidth: true; mono: true; placeholder: "192.168.1.42:37123" }
        TextField { id: code; Layout.preferredWidth: 140; mono: true; placeholder: I18n.tr("Code"); onAccepted: dialog.pair() }
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 4
        spacing: 8
        Button { text: Api.adbDiscovering ? I18n.tr("Searching…") : I18n.tr("Search again"); busy: Api.adbDiscovering; icon: "refresh"; onClicked: dialog.scan() }
        Item { Layout.fillWidth: true }
        Button { text: I18n.tr("Pair"); primary: true; enabled: address.text.trim() !== "" && code.text.trim().length >= 6; onClicked: dialog.pair() }
    }
}
