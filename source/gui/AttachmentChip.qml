import QtQuick
import QtQuick.Controls

Rectangle {
    id: attachmentChip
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
            text: attachmentChip.icon
            color: Theme.muted
        }

        Label {
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, 240)
            text: attachmentChip.name
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
        }

        // Button to remove, which is available when still pending
        ToolButton {
            id: removeButton
            anchors.verticalCenter: parent.verticalCenter
            visible: attachmentChip.removable
            padding: 2
            implicitWidth: implicitHeight
            focusPolicy: Qt.NoFocus
            text: ""
            palette.buttonText: hovered ? Theme.text : Theme.muted
            ToolTip.text: "Remove"
            ToolTip.visible: hovered
            ToolTip.delay: 500
            onClicked: attachmentChip.removed()

            background: Rectangle {
                visible: removeButton.hovered
                color: Theme.border
                radius: 4
            }
        }
    }
}
