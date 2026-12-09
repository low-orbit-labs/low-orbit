import QtQuick
import QtQuick.Controls

// An attachment, by its icon and name. One that can be taken off has a button that signals removed.
Rectangle {
    id: chip
    required property string name
    required property string icon
    property bool removable: false
    signal removed()
    implicitWidth: row.implicitWidth + (removable ? 6 : 12)
    implicitHeight: row.implicitHeight + 6
    radius: 6
    color: Theme.surface
    border.color: Theme.border

    Row {
        id: row
        x: 6
        anchors.verticalCenter: parent.verticalCenter
        spacing: 6

        Label {
            anchors.verticalCenter: parent.verticalCenter
            text: chip.icon
            color: Theme.muted
        }

        Label {
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, 240)
            text: chip.name
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            color: Theme.text
        }

        // Codicons' close.
        ToolButton {
            id: removeButton
            anchors.verticalCenter: parent.verticalCenter
            visible: chip.removable
            padding: 2
            implicitWidth: implicitHeight
            focusPolicy: Qt.NoFocus
            text: ""
            palette.buttonText: hovered ? Theme.text : Theme.muted
            ToolTip.text: "Remove"
            ToolTip.visible: hovered
            ToolTip.delay: 500
            onClicked: chip.removed()

            background: Rectangle {
                visible: removeButton.hovered
                color: Theme.border
                radius: 4
            }
        }
    }
}
