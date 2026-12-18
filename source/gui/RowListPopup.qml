import QtQuick
import QtQuick.Layouts

// A list of rows that opens above a part of the status bar, like the model, or a button, like the Settings page's
// pickers, lined up with its left end, or its right end on the window's right half. A searchable popup has a field
// over the rows, which opens empty and with the keys. What's typed there is the query, and Enter picks the first row
// with a target. Anything else put in the popup goes below the rows, like the model picker's efforts.
PopupBox {
    id: rowListPopup
    property alias rows: list.rows
    property alias tree: list.tree
    property bool searchable: false
    property alias query: search.text
    // The bar it opens above, set to let the rows fill the room above the bar, like a folder's files. Otherwise they
    // stop at the list's own height.
    property Item fillAbove: null
    signal picked(var row)
    signal toggled(var row)
    signal acted(var row, string name)
    width: 320
    y: -height - 6
    onAboutToShow: search.text = ""
    onOpened: if (searchable) search.forceActiveFocus()

    function getRoomAbove(bar) {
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

    OneLineTextField {
        id: search
        Layout.fillWidth: true
        Layout.bottomMargin: 4
        visible: rowListPopup.searchable
        KeyNavigation.down: list
        onAccepted: {
            const first = list.rows.find(row => row.target);
            if (first)
                rowListPopup.picked(first);
        }
    }

    RowList {
        id: list
        above: rowListPopup.searchable ? search : null
        maximumHeight: rowListPopup.fillAbove ? rowListPopup.getRoomAbove(rowListPopup.fillAbove) - y : 12 * rowHeight
        onPicked: row => rowListPopup.picked(row)
        onToggled: row => rowListPopup.toggled(row)
        onActed: (row, name) => rowListPopup.acted(row, name)
    }
}
