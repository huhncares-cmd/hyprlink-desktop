pragma Singleton
import QtQuick

// Texts in the language of HyprLink. The English text is the key, ../../locale/<language>.json holds
// the others; i18n.py reads the same files. Every binding with tr() follows `language` by itself.
QtObject {
    id: i18n

    property string language: "en"
    readonly property var texts: language === "en" ? ({}) : _load(language)

    function _load(lang) {
        try {
            const xhr = new XMLHttpRequest();
            xhr.open("GET", Qt.resolvedUrl("../../locale/" + lang + ".json"), false);
            xhr.send();
            return JSON.parse(xhr.responseText);
        } catch (e) {
            console.warn("No texts for " + lang + ": " + e);
            return {};
        }
    }

    function tr(text, values) {
        const out = texts[text] || text;
        return values ? out.replace(/\{(\w+)\}/g, (all, name) => values[name] === undefined ? all : String(values[name])) : out;
    }

    // "7.6" or "7,6"
    function decimal(value, digits) {
        const text = Number(value).toFixed(digits);
        return language === "de" ? text.replace(".", ",") : text;
    }

    function percent(value) { return value + (language === "de" ? "\u00a0%" : "%"); }
}
