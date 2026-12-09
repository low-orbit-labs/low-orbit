import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: tab
    required property var session
    property Block selection: null
    signal openPage(string kind)

    function select(block) {
        if (selection && selection !== block)
            selection.deselect();
        selection = block;
        inputBox.deselect();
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
                required property string command
                required property string output
                // The command's exit status, or -1 while it runs and -2 while it waits for the one before it.
                required property int status
                // How long the command has taken, as the session words it, counting while it runs; empty at first.
                required property string duration
                width: ListView.view.width
                spacing: 4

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
                }
            }
        }

        InputBox {
            id: inputBox
            Layout.fillWidth: true
            Layout.margins: 8
            visible: !tab.session.interactive
            focus: !tab.session.running
            mode: tab.session.mode
            history: tab.session.history
            // Only sessions that complete their input, like the terminal's, have completion.
            completion: tab.session.completion ?? null
            onSubmitted: text => tab.session.submit(text)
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
        focus: !!tab.session.running
        Keys.onPressed: event => {
            // With Shift or Alt too, it would still send the interrupt.
            if (event.key !== Qt.Key_C || !(event.modifiers & Qt.ControlModifier))
                tab.session.press_key(event.key, event.modifiers, event.text);
            else if (event.matches(StandardKey.Copy) && tab.selection)
                tab.selection.copySelection();
            event.accepted = true;
        }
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
