import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

CenteredPopup {
    id: errorPopup
    property string reason
    borderColor: Theme.red

    function show(reason) {
        errorPopup.reason = reason;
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
            onClicked: errorPopup.close()
        }

        // By default, clicking outside also closes this popup.
    }

    Label {
        Layout.fillWidth: true
        Layout.margins: 8
        text: Markdown.render(Metacommands.color_commands(errorPopup.reason))
        textFormat: Text.RichText
        wrapMode: Text.Wrap
    }
}
