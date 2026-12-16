import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Says why a meta-command couldn't be done, like /git with no changes. Escape closes it, as its corner says, and so
// does its × or a click outside.
CenteredPopup {
    id: popup
    property string reason

    function show(reason) {
        popup.reason = reason;
        open();
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.leftMargin: 8
            text: "ESC"
            color: Theme.muted
        }

        Item {
            Layout.fillWidth: true
        }

        ToolButton {
            text: "×"
            padding: 2
            focusPolicy: Qt.NoFocus
            onClicked: popup.close()
        }
    }

    Label {
        Layout.fillWidth: true
        Layout.margins: 8
        text: Markdown.render(MetaCommands.color_commands(popup.reason))
        textFormat: Text.RichText
        wrapMode: Text.Wrap
    }
}
