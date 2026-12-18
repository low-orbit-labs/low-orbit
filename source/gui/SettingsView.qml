import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: settingsView
    required property string title
    default property alias content: column.data

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        contentHeight: column.implicitHeight + 2 * column.margin

        ColumnLayout {
            id: column
            readonly property int margin: 24
            x: Math.max(margin, (scroll.availableWidth - width) / 2)
            y: margin
            width: Math.min(640, scroll.availableWidth - 2 * margin)
            spacing: 16

            Label {
                text: settingsView.title
                font.pointSize: Fonts.font.pointSize * 1.5
                font.bold: true
            }
        }
    }
}
