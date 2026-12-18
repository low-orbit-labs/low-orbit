import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The answer to a /btw question as it comes in, under the question. It isn't kept in the session. The popup takes the
// keyboard, so Esc closes it without stopping the agent. Closing it drops an answer that's still coming.
Item {
    id: btwPopup
    required property var tab
    readonly property var session: tab.session

    function open() {
        btw.open();
    }

    PopupBox {
        id: btw
        parent: btwPopup.tab.input
        y: -height - 6
        width: parent.width
        padding: 12
        onOpened: answerView.forceActiveFocus()
        onClosed: btwPopup.session.close_btw()

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: answer.leftPadding
            Layout.bottomMargin: 8
            text: btwPopup.session.btw.question ?? ""
            color: Theme.muted
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }

        Label {
            Layout.leftMargin: answer.leftPadding
            visible: (btwPopup.session.btw.text ?? "") === ""
            text: "Answering…"
            color: Theme.muted
        }

        Flickable {
            id: answerView
            visible: (btwPopup.session.btw.text ?? "") !== ""
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(answer.height, btwPopup.Window.height / 2)
            contentHeight: answer.height
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            Keys.onPressed: event => {
                if (event.matches(StandardKey.Copy)) {
                    answer.copySelection();
                    event.accepted = true;
                }
            }

            Block {
                id: answer
                width: answerView.width
                text: btwPopup.session.btw.text ?? ""
                textFormat: Text.RichText
                textFont: Fonts.prose
                codeButtons: true
                boxed: false
                edge: "transparent"
                palette.windowText: btwPopup.session.btw.failed ? Theme.red : Theme.text
            }
        }
    }
}
