import QtQuick
import QtQuick.Layouts
import HyprCore

// Rows that belong together. The rows (ListItem, GroupBox) round their outer corners themselves,
// depending on whether they are the first or last visible one.
ColumnLayout {
    Layout.fillWidth: true
    spacing: 3
}
