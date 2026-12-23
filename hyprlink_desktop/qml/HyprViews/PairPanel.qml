import QtQuick
import QtQuick.Layouts
import HyprCore
import HyprUi

// QR code of the running pairing, valid once and only for a short time.
ColumnLayout {
    id: panel
    readonly property var session: Api.pairingSession || ({})
    spacing: 14

    Rectangle {
        Layout.alignment: Qt.AlignHCenter
        implicitWidth: 220
        implicitHeight: 220
        radius: 24
        color: "#ffffff"
        Image {
            anchors { fill: parent; margins: 16 }
            source: panel.session.qr_svg_data_uri || ""
            sourceSize: Qt.size(256, 256)
            fillMode: Image.PreserveAspectFit
            smooth: false
        }
    }
    UiText {
        Layout.fillWidth: true
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        size: 14
        muted: true
        text: "Scan this with HyprLink on the phone. The code works once and expires in " + (panel.session.expires_in || 0) + " seconds."
    }
    RowLayout {
        Layout.alignment: Qt.AlignHCenter
        spacing: 8
        Button { text: "Copy link"; icon: "content_copy"; onClicked: Api.runAction("copy_text", { text: panel.session.uri || "" }) }
        Button { text: "New code"; icon: "refresh"; onClicked: Api.runAction("pair_start") }
        IconButton { icon: "close"; tonal: true; hint: "Stop pairing"; onClicked: Api.runAction("pair_cancel") }
    }
}
