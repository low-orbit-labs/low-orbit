import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// A big icon over its label, for the window once every tab is closed. With the keyboard, the one with focus stands out
// as hovering does, and Enter clicks it.
ToolButton {
    id: startButton
    property string glyph
    padding: 16
    focusPolicy: Qt.NoFocus
    readonly property bool raised: hovered || activeFocus
    palette.buttonText: raised ? Theme.text : Theme.muted
    Keys.onReturnPressed: clicked()
    Keys.onEnterPressed: clicked()

    background: Rectangle {
        color: startButton.raised ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : Theme.surface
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
