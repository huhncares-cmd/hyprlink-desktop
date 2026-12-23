pragma Singleton
import QtQuick

// The one hint shown next to the pointer (see IconButton.hint, drawn by HintBubble).
QtObject {
    property Item target: null
    property string text: ""

    function show(item, message) {
        text = message;
        target = item;
    }
    function hide(item) {
        if (target === item) target = null;
    }
}
