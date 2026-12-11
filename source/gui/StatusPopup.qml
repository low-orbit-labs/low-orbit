import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Opens above a part of the status bar, like the model, lined up with its left end, or its right end on the right half.
Popup {
    id: popup
    default property alias content: column.data
    width: 320
    padding: 4
    // Kept inside the window.
    margins: 8
    // For the keyboard to go through its rows.
    focus: true
    y: -height - 6

    function roomAbove(bar) {
        return bar.y - 6 - topPadding - bottomPadding - margins;
    }

    // Closes instead if it's open there already, as when its keys are pressed again.
    function openAbove(item) {
        if (opened && parent === item) {
            close();
            return;
        }
        parent = item;
        const center = item.mapToItem(null, item.width / 2, 0).x;
        x = center > item.Window.width / 2 ? item.width - width : 0;
        open();
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    contentItem: ColumnLayout {
        id: column
        spacing: 0
    }
}
