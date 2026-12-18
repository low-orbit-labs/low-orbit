import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The box every popup is, with its content in a column. A popup opens above a part of the status bar, in the middle
// of the window, or where the app puts it, like the harness's /btw answer above the input.
Popup {
    id: popupBox
    default property alias content: column.data
    property color borderColor: Theme.border
    padding: 4
    // Kept inside the window.
    margins: 8
    // For the keyboard to go to what's in it.
    focus: true

    background: Rectangle {
        color: Theme.surface
        border.color: popupBox.borderColor
        radius: 12
    }

    contentItem: ColumnLayout {
        id: column
        spacing: 0
    }
}
