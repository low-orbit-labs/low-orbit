import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: tab
    required property var session
    property Block selection: null
    // The title bar's buttons, which the find bar drops from.
    property Item windowButtons: null
    signal openPage(string kind)

    function select(block) {
        if (selection && selection !== block)
            selection.deselect();
        selection = block;
        inputBox.deselect();
    }

    // Opens the find bar, or with it open, selects its text to type over.
    function find() {
        findBar.show();
    }

    // Scrolls the search's current match to the middle, unless it's in view already.
    function showMatch() {
        // While it scrolls, the view mustn't follow output to the end.
        blockList.following = false;
        if (!blockList.itemAtIndex(search.row))
            blockList.positionViewAtIndex(search.row, ListView.Contain);
        const match = blockList.itemAtIndex(search.row).rectAt(search.field, search.start);
        if (match.y < blockList.contentY || match.y + match.height > blockList.contentY + blockList.height) {
            const end = blockList.originY + blockList.contentHeight - blockList.height;
            blockList.contentY = Math.max(blockList.originY, Math.min(match.y + (match.height - blockList.height) / 2, end));
        }
        blockList.following = blockList.atYEnd;
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        ListView {
            id: blockList
            // How many characters fit in a block, which the session gives the shell as its size.
            readonly property int columns: Math.floor(sizer.availableWidth / metrics.advanceWidth("M"))
            // Full-screen programs, like vim, get as many lines as fit in view, so their block shows whole.
            readonly property int rows: Math.floor((height - sizer.topPadding - sizer.bottomPadding) / metrics.lineSpacing)
            onColumnsChanged: if (tab.session.resize) tab.session.resize(columns, rows)
            onRowsChanged: if (tab.session.resize) tab.session.resize(columns, rows)
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 8
            clip: true
            spacing: 8
            model: tab.session.blocks
            // Stops at the ends instead of bouncing past them.
            boundsBehavior: Flickable.StopAtBounds
            // Whether the view follows a command's output as it grows: until scrolled up, and again once scrolled back
            // to the end.
            property bool following: true
            onMovementEnded: following = atYEnd
            // A new command brings the view back to the end.
            onCountChanged: {
                following = true;
                Qt.callLater(positionViewAtEnd);
            }
            // Scrolling up builds the blocks scrolled into, which changes the content's height, so it follows only once
            // the scrolling stops.
            onContentHeightChanged: if (following && !moving) Qt.callLater(positionViewAtEnd)
            ScrollBar.vertical: ScrollBar {
                onPressedChanged: blockList.following = !pressed && blockList.atYEnd
            }

            delegate: Column {
                id: entry
                required property int index
                required property string command
                required property string output
                // The command's exit status, or -1 while it runs and -2 while it waits for the one before it.
                required property int status
                // How long the command has taken, as the session words it, counting while it runs; empty at first.
                required property string duration
                width: ListView.view.width
                spacing: 4

                // Where the text at a position in one of its fields shows, in the list's content.
                function rectAt(field, position) {
                    return (field === "command" ? commandBlock : outputBlock).rectAt(position, blockList.contentItem);
                }

                Block {
                    id: commandBlock
                    width: entry.width
                    onSelected: tab.select(commandBlock)
                    // An error with no command, like the AI failing, has only its output block.
                    visible: entry.command !== ""
                    text: entry.command
                    duration: entry.duration
                    // Only sessions that run commands, like the terminal's, can kill one.
                    killable: entry.status === -1 && !!tab.session.kill
                    onKill: tab.session.kill()
                    query: search.query
                    currentMatch: search.row === entry.index && search.field === "command" ? search.start : -1
                }

                Block {
                    id: outputBlock
                    width: entry.width
                    onSelected: tab.select(outputBlock)
                    // A command that prints nothing, like cd, has no output block.
                    visible: entry.output !== ""
                    text: entry.output
                    // Output wraps at the edge, as a terminal does, so its columns line up.
                    wrapMode: Text.WrapAnywhere
                    // The session gives output as rich text, with the colors that programs print.
                    textFormat: Text.RichText
                    boxed: false
                    edge: entry.status < 0 ? Theme.border : entry.status === 0 ? Theme.green : Theme.red
                    query: search.query
                    currentMatch: search.row === entry.index && search.field === "output" ? search.start : -1
                }
            }
        }

        InputBox {
            id: inputBox
            Layout.fillWidth: true
            Layout.margins: 8
            visible: !tab.session.interactive
            // Not while finding, so a command ending doesn't take the keys from the find bar.
            focus: !tab.session.running && !findBar.focused
            mode: tab.session.mode
            history: tab.session.history
            completion: completion
            // Meta-commands, like /rename, are the same in every app; the rest is the session's.
            onSubmitted: text => {
                if (!Commands.run(tab.session, text))
                    tab.session.submit(text);
            }
            onEscaped: tab.session.escape()
            onCopyElsewhere: if (tab.selection) tab.selection.copySelection()
            // Only sessions that color their input, like the terminal's, have highlight.
            Component.onCompleted: if (tab.session.highlight) tab.session.highlight(textDocument)
        }

        StatusBar {
            Layout.fillWidth: true
            status: tab.session.status
            onOpenPage: kind => tab.openPage(kind)
            onRunCommand: command => tab.session.run(command)
            onInsertText: text => inputBox.insertText(text)
        }
    }

    // While a command runs, keys go to it, but Ctrl+C only copies; the kill button interrupts.
    Item {
        id: programKeys
        focus: !!tab.session.running && !findBar.focused
        Keys.onPressed: event => {
            // With Shift or Alt too, it would still send the interrupt.
            if (event.key !== Qt.Key_C || !(event.modifiers & Qt.ControlModifier))
                tab.session.press_key(event.key, event.modifiers, event.text);
            else if (event.matches(StandardKey.Copy) && tab.selection)
                tab.selection.copySelection();
            event.accepted = true;
        }
    }

    // Meta-commands complete in every tab; only sessions that complete the rest of their input, like the terminal's, have
    // completion of their own.
    CommandCompletion {
        id: completion
        session: tab.session.completion ?? null
    }

    // Finds the find bar's text in the blocks while it's open.
    Search {
        id: search
        blocks: tab.session.blocks
        fields: ["command", "output"]
        rich_fields: ["output"]
        query: findBar.shown ? findBar.text : ""
        onMoved: tab.showMatch()
    }

    // Shows only while its tab does.
    FindBar {
        id: findBar
        parent: tab.windowButtons
        visible: findBar.shown && tab.visible
        search: search
        onShownChanged: if (!findBar.shown) (tab.session.running ? programKeys : inputBox).forceActiveFocus()
    }

    // An empty block, never shown, to measure the room a block leaves for its output.
    Block {
        id: sizer
        visible: false
        width: blockList.width
        text: ""
        boxed: false
    }

    FontMetrics {
        id: metrics
        font: sizer.font
    }

    Connections {
        target: tab.session

        function onFill(text) {
            inputBox.fill(text);
        }
    }
}
