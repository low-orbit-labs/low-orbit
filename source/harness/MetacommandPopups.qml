import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The harness's popup that only its meta-commands open: the answer to /btw.
Item {
    id: popups
    required property var tab
    readonly property var session: tab.session

    // Opens the action's popup. Returns false for an action that isn't one of its own.
    function open(action, query) {
        if (action !== "btw")
            return false;
        btw.open();
        return true;
    }

    // The answer to a /btw question as it comes in, under the question. It isn't kept in the session. The popup takes
    // the keyboard, so Esc closes it without stopping the agent. Closing it drops an answer that's still coming.
    PopupBox {
        id: btw
        parent: popups.tab.input
        y: -height - 6
        width: parent.width
        padding: 12
        onOpened: answerView.forceActiveFocus()
        onClosed: popups.session.close_btw()

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: answer.leftPadding
            Layout.bottomMargin: 8
            text: popups.session.btw.question ?? ""
            color: Theme.muted
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }

        Label {
            Layout.leftMargin: answer.leftPadding
            visible: (popups.session.btw.text ?? "") === ""
            text: "Answering…"
            color: Theme.muted
        }

        Flickable {
            id: answerView
            visible: (popups.session.btw.text ?? "") !== ""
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
                text: popups.session.btw.text ?? ""
                textFormat: Text.RichText
                textFont: Fonts.prose
                codeButtons: true
                boxed: false
                edge: "transparent"
                palette.windowText: popups.session.btw.failed ? Theme.red : Theme.text
            }
        }
    }
}
