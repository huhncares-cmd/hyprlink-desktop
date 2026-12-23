import QtQuick
import HyprCore

// Input that grows with its text. Enter sends (`submits`), Shift+Enter starts a new line.
Rectangle {
    id: box
    property alias text: edit.text
    property alias input: edit
    property string placeholder: ""
    property int minHeight: 52
    property int maxHeight: 150
    property bool submits: false
    signal submitted()

    implicitHeight: Math.max(minHeight, Math.min(maxHeight, edit.implicitHeight + 28))
    implicitWidth: 200
    radius: Math.min(26, height / 2)
    color: Theme.containerHigh
    border.width: edit.activeFocus ? 2 : 0
    border.color: Theme.primary

    Flickable {
        id: flick
        anchors { fill: parent; leftMargin: 20; rightMargin: 20; topMargin: 14; bottomMargin: 14 }
        contentWidth: width
        contentHeight: edit.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        function follow(r) {
            if (contentY >= r.y) contentY = r.y;
            else if (contentY + height <= r.y + r.height) contentY = r.y + r.height - height;
        }

        TextEdit {
            id: edit
            width: flick.width
            height: Math.max(implicitHeight, flick.height)
            verticalAlignment: box.submits ? TextEdit.AlignVCenter : TextEdit.AlignTop
            wrapMode: TextEdit.Wrap
            textFormat: TextEdit.PlainText
            selectByMouse: true
            color: Theme.text
            selectionColor: Theme.alpha(Theme.primary, 0.4)
            font.family: Theme.fontSans
            font.pixelSize: Theme.fontSize
            font.variableAxes: Theme.axes(Theme.fontSize, 450, 0)
            onCursorRectangleChanged: flick.follow(cursorRectangle)
            Keys.onPressed: (event) => {
                if (!box.submits || (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter) || (event.modifiers & Qt.ShiftModifier)) return;
                event.accepted = true;
                box.submitted();
            }
            UiText {
                anchors { left: parent.left; right: parent.right; top: box.submits ? undefined : parent.top; verticalCenter: box.submits ? parent.verticalCenter : undefined }
                visible: edit.text === ""
                text: box.placeholder
                muted: true
            }
        }
    }
    TapHandler { onTapped: edit.forceActiveFocus() }
}
