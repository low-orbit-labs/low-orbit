import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: confirmDialog
    property string text
    property string button
    property var action: null // What the red button does
    property string other // Optional button
    property var otherAction: null
    property Item focused: null // Give focus back after closing
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(360, parent ? parent.width - 32 : 360)
    padding: 16
    modal: true
    focus: true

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
