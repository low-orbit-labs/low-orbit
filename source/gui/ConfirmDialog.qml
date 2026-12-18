import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Asks before something that can't be undone, like deleting a chat. Over the dimmed window it shows the question, and
// Cancel beside a red button that does it. Enter does it too. Escape or a click outside cancels.
Popup {
    id: confirmDialog
    property string text
    property string button
    // What the red button does, kept until it's clicked or the dialog is cancelled.
    property var action: null
    // An optional button between Cancel and the red one, like Keep files beside Undo changes, and what it does.
    property string other
    property var otherAction: null
    // What had focus before the dialog opened, like the field searching chats. It gets focus back on close.
    property Item focused: null
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(360, parent ? parent.width - 32 : 360)
    padding: 16
    modal: true
    focus: true

    // Asks confirm, {text, button, other}: calls then on the red button, or otherwise on the other button.
    function ask(confirm, then, otherwise) {
        text = confirm.text;
        button = confirm.button;
        action = then;
        other = confirm.other ?? "";
        otherAction = otherwise ?? null;
        focused = parent.Window.activeFocusItem;
        open();
    }

    function accept() {
        const then = action;
        close();
        then();
    }

    function acceptOther() {
        const then = otherAction;
        close();
        then();
    }

    onClosed: {
        action = null;
        otherAction = null;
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
        Keys.onReturnPressed: confirmDialog.accept()
        Keys.onEnterPressed: confirmDialog.accept()

        Label {
            Layout.fillWidth: true
            text: Markdown.render(confirmDialog.text)
            textFormat: Text.RichText
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 8

            Button {
                text: "Cancel"
                focusPolicy: Qt.NoFocus
                onClicked: confirmDialog.close()
            }

            Button {
                visible: confirmDialog.other !== ""
                text: confirmDialog.other
                focusPolicy: Qt.NoFocus
                onClicked: confirmDialog.acceptOther()
            }

            Button {
                text: confirmDialog.button
                focusPolicy: Qt.NoFocus
                palette.button: Theme.red
                palette.buttonText: Theme.base
                onClicked: confirmDialog.accept()
            }
        }
    }
}
