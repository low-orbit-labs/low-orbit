import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// A big icon over its label, for the window once every tab is closed.
ToolButton {
    id: startButton
    property string glyph
    padding: 16
    focusPolicy: Qt.NoFocus
    palette.buttonText: hovered ? Theme.text : Theme.muted

    background: Rectangle {
        color: startButton.hovered ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : Theme.surface
        radius: 12
    }

    contentItem: ColumnLayout {
        spacing: 8

        Label {
            Layout.alignment: Qt.AlignHCenter
            text: startButton.glyph
            font.pointSize: startButton.font.pointSize * 3
            color: startButton.palette.buttonText
        }

        Label {
            Layout.alignment: Qt.AlignHCenter
            text: startButton.text
            color: startButton.palette.buttonText
        }
    }
}
