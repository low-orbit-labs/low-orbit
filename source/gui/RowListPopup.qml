import QtQuick
import QtQuick.Layouts

PopupBox {
    id: rowListPopup
    property alias rows: list.rows
    property alias tree: list.tree
    property alias clickable: list.clickable
    property bool searchable: false
    property alias query: search.text
    property Item fillAbove: null
    signal picked(var row)
    signal toggled(var row)
    signal buttonClicked(var row, string name)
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
        onButtonClicked: (row, name) => rowListPopup.buttonClicked(row, name)
    }
}
