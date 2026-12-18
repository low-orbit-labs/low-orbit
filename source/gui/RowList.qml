import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// A list of rows, as status.py's make_row makes them, for a status bar popup or a page, like the start page's saved
// chats. An item can have buttons, each {name, icon, tip}. An item or a button with confirm, {text, button}, asks
// first.
ListView {
    id: rowList
    property var rows: []
    // Whether the rows are a tree, like folders and files: each is indented by its depth, and a folder starts with a
    // triangle that opens or closes it.
    property bool tree: false
    readonly property real rowHeight: Math.ceil(metrics.height) + 8
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    signal picked(var row)
    // A folder's triangle was clicked.
    signal toggled(var row)
    // One of an item's buttons was clicked, by its name.
    signal acted(var row, string name)
    property real maximumHeight: 12 * rowHeight
    Layout.fillWidth: true
    Layout.preferredHeight: Math.min(contentHeight, maximumHeight)
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    Component.onCompleted: model = rows
    // What Up from the first item goes to, like a search field over the list.
    property Item above
    // In a popup the list has the keys unless something else there takes them, like a search field. With the keys, the
    // first item is current, Up and Down move between items, the current item is raised like a hovered one, and Enter
    // picks it. In a tree, Right opens the current folder, Left closes it, and Tab does either.
    focus: true
    keyNavigationEnabled: false
    onActiveFocusChanged: {
        if (activeFocus && rows[currentIndex]?.kind !== "item") {
            currentIndex = -1;
            step(1);
        }
    }
    Keys.onUpPressed: if (!step(-1) && above) above.forceActiveFocus()
    Keys.onDownPressed: step(1)
    Keys.onLeftPressed: if (tree && rows[currentIndex]?.expanded === true) toggled(rows[currentIndex])
    Keys.onRightPressed: if (tree && rows[currentIndex]?.expanded === false) toggled(rows[currentIndex])
    Keys.onTabPressed: event => {
        if (tree && typeof rows[currentIndex]?.expanded === "boolean")
            toggled(rows[currentIndex]);
        event.accepted = tree;
    }
    Keys.onReturnPressed: if (rows[currentIndex]?.kind === "item") pick(rows[currentIndex])
    Keys.onEnterPressed: if (rows[currentIndex]?.kind === "item") pick(rows[currentIndex])

    function step(by) {
        for (let index = currentIndex + by; index >= 0 && index < rows.length; index += by) {
            if (rows[index].kind === "item") {
                currentIndex = index;
                // The first item shows with the headings above it, even while the list opens and has no height yet.
                if (rows.slice(0, index).some(row => row.kind === "item"))
                    positionViewAtIndex(index, ListView.Contain);
                else
                    positionViewAtBeginning();
                return true;
            }
        }
        return false;
    }

    function pick(data) {
        if (data.confirm)
            confirmation.ask(data.confirm, () => rowList.picked(data));
        else
            rowList.picked(data);
    }

    // The model is set here rather than bound, so new rows, like when a folder in a tree opens, keep the scroll and
    // the current item instead of going back to the top.
    onRowsChanged: {
        const y = contentY;
        const current = currentIndex;
        model = rows;
        currentIndex = current < rows.length ? current : -1;
        forceLayout();
        contentY = Math.max(originY, Math.min(y, originY + contentHeight - height));
    }

    FontMetrics {
        id: metrics
        font: Fonts.font
    }

    ConfirmDialog {
        id: confirmation
    }

    delegate: Label {
        id: row
        required property var modelData
        readonly property bool isItem: modelData.kind === "item"
        readonly property bool expandable: modelData.expanded === true || modelData.expanded === false
        // Where the row starts, after its indent in a tree, and where its icon goes, after a folder's triangle.
        readonly property real lead: rowList.tree ? 8 + 16 * (modelData.depth ?? 0) : 8
        readonly property real iconX: expandable ? lead + 16 : lead
        width: ListView.view.width
        height: isItem ? rowList.rowHeight : implicitHeight
        // The text follows the icon, unless an item in a tree has none, like the top folder.
        leftPadding: !isItem ? lead : rowList.tree && modelData.icon === "" ? iconX : iconX + 20
        // Clear of the buttons while they show, and of its detail.
        rightPadding: 8 + (buttons.visible ? buttons.width : 0) + (detail.visible ? detail.implicitWidth + 12 : 0)
        topPadding: 4
        bottomPadding: 4
        verticalAlignment: Text.AlignVCenter
        text: modelData.text
        textFormat: Text.PlainText
        elide: isItem ? Text.ElideRight : Text.ElideNone
        wrapMode: isItem ? Text.NoWrap : Text.Wrap
        font.bold: modelData.kind === "heading" || modelData.current
        color: modelData.current ? Theme.accent2 : isItem ? Theme.text : Theme[modelData.style] ?? Theme.muted

        background: Rectangle {
            radius: 8
            color: row.isItem && (hover.hovered || row.modelData.picked || row.ListView.isCurrentItem && rowList.activeFocus) ? rowList.raisedColor : "transparent"
        }

        // Codicons' triangle-down when open and triangle-right when closed.
        Label {
            x: row.lead
            anchors.verticalCenter: parent.verticalCenter
            visible: row.expandable
            text: row.modelData.expanded ? "" : ""
            color: Theme.muted
        }

        // Codicons' check.
        Label {
            x: row.iconX
            anchors.verticalCenter: parent.verticalCenter
            visible: row.isItem
            text: row.modelData.picked ? "" : row.modelData.icon
            color: row.modelData.picked ? Theme.accent2 : Theme[row.modelData.style] ?? Theme.muted
            ToolTip.text: row.modelData.icon_button?.tip ?? ""
            ToolTip.visible: iconHover.hovered
            ToolTip.delay: 500

            // The same hover background as the buttons'.
            background: Rectangle {
                anchors.fill: parent
                anchors.margins: -iconHover.margin
                visible: iconHover.hovered
                color: Theme.border
                radius: 6
            }

            HoverHandler {
                id: iconHover
                enabled: !!row.modelData.icon_button
                margin: 2
            }
        }

        HoverHandler {
            id: hover
            enabled: row.isItem
            cursorShape: Qt.PointingHandCursor
        }

        // A click before the icon is on the triangle, and one on an icon that's a button is on that button.
        TapHandler {
            enabled: row.isItem
            onTapped: eventPoint => {
                const data = row.modelData;
                if (row.expandable && eventPoint.position.x < row.iconX)
                    rowList.toggled(data);
                else if (iconHover.hovered)
                    rowList.acted(data, data.icon_button.name);
                else
                    rowList.pick(data);
            }
        }

        // An item's detail, if it has one, muted at its right end, like how long a command has run; left of its buttons
        // while they show.
        Label {
            id: detail
            anchors.right: buttons.visible ? buttons.left : parent.right
            anchors.rightMargin: buttons.visible ? 6 : 8
            anchors.verticalCenter: parent.verticalCenter
            visible: row.isItem && (row.modelData.detail ?? "") !== ""
            text: row.modelData.detail ?? ""
            color: Theme.muted
        }

        Row {
            id: buttons
            anchors.right: parent.right
            anchors.rightMargin: 4
            anchors.verticalCenter: parent.verticalCenter
            visible: hover.hovered && (row.modelData.buttons ?? []).length > 0

            Repeater {
                model: row.modelData.buttons ?? []

                ToolButton {
                    id: button
                    required property var modelData
                    implicitWidth: implicitHeight
                    padding: 2
                    focusPolicy: Qt.NoFocus
                    text: modelData.icon
                    palette.buttonText: hovered ? Theme.text : Theme.muted
                    ToolTip.text: modelData.tip
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    onClicked: {
                        const data = row.modelData;
                        const name = modelData.name;
                        if (modelData.confirm)
                            confirmation.ask(modelData.confirm, () => rowList.acted(data, name));
                        else
                            rowList.acted(data, name);
                    }

                    background: Rectangle {
                        visible: button.hovered
                        color: Theme.border
                        radius: 6
                    }
                }
            }
        }
    }
}
