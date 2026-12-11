import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The harness's popups for its status bar.
Item {
    required property var bar

    function open(action, segment, query) {
        const popup = ({ sessions: sessionList, sandbox: sandbox, commands: commands, subagents: subagents, folders: folders, git: changes, btw: btw })[action];
        if (!popup)
            return;
        if (action === "commands")
            bar.status.name_commands();
        popup.openAbove(action === "btw" ? bar.input ?? segment : segment);
        if (action === "sessions" && query)
            sessionSearch.text = query;
    }

    // The sessions saved in the tab's folder, with its own in bold; one picked opens in a new tab, or its tab if it's
    // open. Typing finds them by their names, and Enter opens the first found.
    StatusPopup {
        id: sessionList
        focus: true
        onAboutToShow: sessionSearch.text = ""
        onOpened: sessionSearch.forceActiveFocus()

        FindField {
            id: sessionSearch
            Layout.fillWidth: true
            Layout.bottomMargin: 4
            KeyNavigation.down: sessionRows
            onAccepted: {
                const first = sessionRows.rows.find(row => row.target);
                if (first) {
                    sessionList.close();
                    bar.openTab(first.target);
                }
            }
        }

        PopupList {
            id: sessionRows
            above: sessionSearch
            maximumHeight: sessionList.roomAbove(bar) - y
            rows: {
                if (!sessionList.visible)
                    return [];
                // Read so the rows follow the sessions changing, like one being deleted.
                bar.status.sessions;
                return bar.status.find(sessionSearch.text);
            }
            onPicked: row => {
                if (row.action) {
                    bar.status.act(row.action, row.workspace);
                    return;
                }
                sessionList.close();
                bar.openTab(row.target);
            }
            onActed: (row, name) => bar.status.act(name, row.target)
        }
    }

    // The folders added besides the tab's, each with a button that removes it.
    StatusPopup {
        id: folders
        width: Math.min(480, bar.width - 16)

        PopupList {
            rows: folders.visible ? bar.status.folders : []
            onActed: (row, name) => bar.status.act(name, row.target)
        }
    }

    // Why commands aren't sandboxed.
    StatusPopup {
        id: sandbox
        width: Math.min(480, bar.width - 16)

        PopupList {
            rows: sandbox.visible ? bar.status.sandbox : []
        }
    }

    // The subagents working, each with how long it has worked and the tokens it used, and a button that stops it; one
    // picked opens its transcript.
    StatusPopup {
        id: subagents
        width: Math.min(480, bar.width - 16)

        PopupList {
            rows: subagents.visible ? bar.status.subagents : []
            onPicked: row => {
                subagents.close();
                bar.openTab(row.target);
            }
            onActed: (row, name) => bar.status.act(name, row.target)
        }
    }

    // The commands running, by the names the assistant gives them, each with how long it has run, and a button that kills
    // it.
    StatusPopup {
        id: commands
        width: Math.min(480, bar.width - 16)

        PopupList {
            rows: commands.visible ? bar.status.commands : []
            onActed: (row, name) => bar.status.act(name, row.target)
        }
    }

    // The files the session changed, grouped as git status groups them, like the terminal's; one picked is put in the
    // input, as an @ include. Above them, Review and stage does what /git does.
    StatusPopup {
        id: changes

        PopupList {
            rows: changes.visible ? bar.status.changes : []
            onPicked: row => {
                changes.close();
                if (row.review)
                    bar.status.review();
                else
                    bar.insertText(row.insert);
            }
        }
    }

    // The answer to a /btw question as it comes in, under the question; it isn't kept in the session. It opens just
    // above the input box, as wide as it, and grows up to half the window. It has the keyboard, so Esc closes it
    // without stopping the agent. Closing it drops an answer still coming.
    StatusPopup {
        id: btw
        width: bar.input?.width ?? bar.width - 16
        padding: 12
        onOpened: answerView.forceActiveFocus()
        onClosed: bar.status.close_btw()

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: answer.leftPadding
            Layout.bottomMargin: 8
            text: bar.status.btw.question ?? ""
            color: Theme.muted
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }

        Label {
            Layout.leftMargin: answer.leftPadding
            visible: (bar.status.btw.text ?? "") === ""
            text: "Answering…"
            color: Theme.muted
        }

        Flickable {
            id: answerView
            visible: (bar.status.btw.text ?? "") !== ""
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(answer.height, bar.Window.height / 2)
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
                text: bar.status.btw.text ?? ""
                textFormat: Text.RichText
                codeButtons: true
                boxed: false
                edge: "transparent"
                palette.windowText: bar.status.btw.failed ? Theme.red : Theme.text
            }
        }
    }
}
