import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The rows of a status bar popup, as status.py's popup_row makes them: headings, notes, and items to click, each item
// with its icon, or a check if it's the one chosen, and in bold and color if it's the current one. An item can have
// buttons too, each {name, icon, tip}, shown while hovering over it, and its icon can be one, {name, tip}, like a pinned
// chat's, which unpins it. An item or button with confirm, {text, button}, like one that deletes, asks first in a
// ConfirmDialog.
ListView {
    id: list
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
    Layout.fillWidth: true
    Layout.preferredHeight: Math.min(contentHeight, 12 * rowHeight)
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    Component.onCompleted: model = rows

    // Set here rather than bound, so new rows, like when a folder in a tree opens, keep the scroll where it was instead
    // of going back to the top.
    onRowsChanged: {
        const y = contentY;
        model = rows;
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
        readonly property real lead: list.tree ? 8 + 16 * (modelData.depth ?? 0) : 8
        readonly property real iconX: expandable ? lead + 16 : lead
        width: ListView.view.width
        height: isItem ? list.rowHeight : implicitHeight
        // The text follows the icon, unless an item in a tree has none, like the top folder.
        leftPadding: !isItem ? lead : list.tree && modelData.icon === "" ? iconX : iconX + 20
        // Clear of the buttons while they show.
        rightPadding: 8 + (buttons.visible ? buttons.width : 0)
        topPadding: 4
        bottomPadding: 4
        verticalAlignment: Text.AlignVCenter
        text: modelData.text
        textFormat: Text.PlainText
        elide: isItem ? Text.ElideMiddle : Text.ElideNone
        wrapMode: isItem ? Text.NoWrap : Text.Wrap
        font.bold: modelData.kind === "heading" || modelData.current
        color: modelData.current ? Theme.accent2 : isItem ? Theme.text : Theme[modelData.style] ?? Theme.muted

        background: Rectangle {
            radius: 8
            color: row.isItem && (hover.hovered || row.modelData.chosen) ? list.raisedColor : "transparent"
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
            text: row.modelData.chosen ? "" : row.modelData.icon
            color: row.modelData.chosen ? Theme.accent2 : Theme[row.modelData.style] ?? Theme.muted
            ToolTip.text: row.modelData.icon_button?.tip ?? ""
            ToolTip.visible: iconHover.hovered
            ToolTip.delay: 500

            // Like the buttons'.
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
                    list.toggled(data);
                else if (iconHover.hovered)
                    list.acted(data, data.icon_button.name);
                else if (data.confirm)
                    confirmation.ask(data.confirm, () => list.picked(data));
                else
                    list.picked(data);
            }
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
                            confirmation.ask(modelData.confirm, () => list.acted(data, name));
                        else
                            list.acted(data, name);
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
