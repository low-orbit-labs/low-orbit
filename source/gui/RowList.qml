import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ListView {
    id: rowList
    property var rows: []
    property bool tree: false // File explorer in terminal is a tree
    property bool clickable: true // Git popup in terminal isn't
    readonly property real rowHeight: Math.ceil(metrics.height) + 8
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    signal picked(var row)
    signal toggled(var row)
    signal buttonClicked(var row, string name)
    property real maximumHeight: 12 * rowHeight
    Layout.fillWidth: true
    Layout.preferredHeight: Math.min(contentHeight, maximumHeight)
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    Component.onCompleted: model = rows
    property Item above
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

    delegate: Label {
        id: row
        required property var modelData
        readonly property bool isItem: modelData.kind === "item"
        readonly property bool expandable: modelData.expanded === true || modelData.expanded === false
        readonly property real lead: rowList.tree ? 8 + 16 * (modelData.depth ?? 0) : 8
        readonly property real iconX: expandable ? lead + 16 : lead
        width: ListView.view.width
        height: isItem ? rowList.rowHeight : implicitHeight
        leftPadding: !isItem ? lead : rowList.tree && modelData.icon === "" ? iconX : iconX + 20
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
            color: row.isItem && rowList.clickable && (hover.hovered || row.modelData.picked || row.ListView.isCurrentItem && rowList.activeFocus) ? rowList.raisedColor : "transparent"
        }

        Label {
            x: row.lead
            anchors.verticalCenter: parent.verticalCenter
            visible: row.expandable
            text: row.modelData.expanded ? "" : ""
            color: Theme.muted
        }

        Label {
            x: row.iconX
            anchors.verticalCenter: parent.verticalCenter
            visible: row.isItem
            text: row.modelData.picked ? "" : row.modelData.icon
            color: row.modelData.picked ? Theme.accent2 : Theme[row.modelData.style] ?? Theme.muted
            ToolTip.text: row.modelData.icon_button?.tip ?? ""
            ToolTip.visible: iconHover.hovered
            ToolTip.delay: 500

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
            enabled: row.isItem && rowList.clickable
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            enabled: row.isItem && rowList.clickable
            onTapped: eventPoint => {
                const data = row.modelData;
                if (row.expandable && eventPoint.position.x < row.iconX)
                    rowList.toggled(data);
                else if (iconHover.hovered)
                    rowList.buttonClicked(data, data.icon_button.name);
                else
                    rowList.pick(data);
            }
        }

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
                            confirmation.ask(modelData.confirm, () => rowList.buttonClicked(data, name));
                        else
                            rowList.buttonClicked(data, name);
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

    ConfirmDialog {
        id: confirmation
    }
}
