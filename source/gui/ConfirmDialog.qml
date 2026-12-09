import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Asks before something that can't be undone, like deleting a chat, over the dimmed window: its question, and Cancel
// beside a red button that does it. Enter does it too; Escape or a click outside cancels.
Popup {
    id: dialog
    property string text
    property string button
    // What the red button does, kept until it's clicked or the dialog is cancelled.
    property var action: null
    // What had focus before it opened, like the field searching chats, which gets it back.
    property Item focused: null
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(360, parent ? parent.width - 32 : 360)
    padding: 16
    modal: true
    focus: true

    // Asks the question of confirm, {text, button}, and calls then if it's confirmed.
    function ask(confirm, then) {
        text = confirm.text;
        button = confirm.button;
        action = then;
        focused = parent.Window.activeFocusItem;
        open();
    }

    function accept() {
        const then = action;
        close();
        then();
    }

    onClosed: {
        action = null;
        if (focused)
            focused.forceActiveFocus();
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    Overlay.modal: Rectangle {
        color: Qt.rgba(0, 0, 0, 0.5)
    }

    contentItem: ColumnLayout {
        spacing: 16
        focus: true
        Keys.onReturnPressed: dialog.accept()
        Keys.onEnterPressed: dialog.accept()

        Label {
            Layout.fillWidth: true
            text: dialog.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 8

            Button {
                text: "Cancel"
                focusPolicy: Qt.NoFocus
                onClicked: dialog.close()
            }

            Button {
                text: dialog.button
                focusPolicy: Qt.NoFocus
                palette.button: Theme.red
                palette.buttonText: Theme.base
                onClicked: dialog.accept()
            }
        }
    }
}
