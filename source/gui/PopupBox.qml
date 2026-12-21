import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: popupBox
    default property alias content: column.data
    property color borderColor: Theme.border
    padding: 4
    // Kept inside the window.
    margins: 8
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
