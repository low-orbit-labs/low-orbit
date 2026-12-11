import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// A box on a page holding related settings, under a heading and a line about them.
Frame {
    id: section
    property string title
    property string description
    default property alias content: column.data
    Layout.fillWidth: true
    padding: 16

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    ColumnLayout {
        id: column
        width: parent.width
        spacing: 12

        Label {
            visible: section.title !== ""
            text: section.title
            font.bold: true
        }

        Label {
            Layout.fillWidth: true
            visible: section.description !== ""
            text: section.description
            wrapMode: Text.Wrap
            color: Theme.muted
        }
    }
}
