import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Frame {
    id: settingsSection
    property string title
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
            visible: settingsSection.title !== ""
            text: settingsSection.title
            font.bold: true
        }
    }
}
