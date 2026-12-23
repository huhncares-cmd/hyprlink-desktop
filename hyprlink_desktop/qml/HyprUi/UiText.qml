import QtQuick
import HyprCore

// Text in HyprLink's typeface. `muted`/`small`/`strong`/`mono` cover running text,
// `title` is the rounder, heavier cut for headings and big numbers.
Text {
    id: label
    property bool muted: false
    property bool small: false
    property bool strong: false
    property bool mono: false
    property bool title: false
    property real size: small ? Theme.fontSmall : title ? 17 : Theme.fontSize

    color: muted ? Theme.textDim : Theme.text
    textFormat: Text.PlainText
    font.family: mono ? Theme.fontMono : Theme.fontSans
    font.pixelSize: size
    font.variableAxes: mono ? ({}) : Theme.axes(size, title || strong ? 600 : 450, title ? 100 : 0)
    font.weight: mono && strong ? Font.DemiBold : Font.Normal
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
}
