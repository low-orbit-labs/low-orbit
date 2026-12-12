import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The harness's popup that isn't its status bar's: /btw's answer.
Item {
    id: popups
    required property var tab
    readonly property var status: tab.session.status

    // Whether the action is one of its own.
    function open(action, query) {
        if (action !== "btw")
            return false;
        btw.open();
        return true;
    }

    // The answer to a /btw question as it comes in, under the question; it isn't kept in the session. It opens just
    // above the input box, as wide as it, and grows up to half the window. It has the keyboard, so Esc closes it
    // without stopping the agent. Closing it drops an answer still coming.
    PopupBox {
        id: btw
        parent: popups.tab.input
        y: -height - 6
        width: parent.width
        padding: 12
        onOpened: answerView.forceActiveFocus()
        onClosed: popups.status.close_btw()

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: answer.leftPadding
            Layout.bottomMargin: 8
            text: popups.status.btw.question ?? ""
            color: Theme.muted
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }

        Label {
            Layout.leftMargin: answer.leftPadding
            visible: (popups.status.btw.text ?? "") === ""
            text: "Answering…"
            color: Theme.muted
        }

        Flickable {
            id: answerView
            visible: (popups.status.btw.text ?? "") !== ""
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(answer.height, popups.Window.height / 2)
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
                text: popups.status.btw.text ?? ""
                textFormat: Text.RichText
                textFont: Fonts.prose
                codeButtons: true
                boxed: false
                edge: "transparent"
                palette.windowText: popups.status.btw.failed ? Theme.red : Theme.text
            }
        }
    }
}
