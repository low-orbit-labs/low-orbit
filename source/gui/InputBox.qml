import QtQuick
import QtQuick.Controls

TextArea {
    id: input
    property string mode
    // Gives earlier entries for Up and Down; see history.py.
    property var history
    // Completes on Tab and offers a lone completion as ghost text; see commands.py's Completion.
    property var completion
    // Takes a paste that isn't text, like the chat's of an image, and gives whether it did; text is pasted as usual.
    property var takePaste: null
    // The mode's color by the theme's name for it, as the session gives it, like each of the harness's modes its own;
    // accent2 if it gives none.
    property string modeStyle: ""
    readonly property color modeColor: modeStyle !== "" ? Theme[modeStyle] ?? Theme.color(modeStyle) : Theme.accent2
    // Whether the mode breathes slowly, like the terminal's while its AI is thinking.
    property bool modePulsing: false
    // How strongly the mode shows, which changes as it breathes.
    property real pulse: 1
    // Outlined red while it holds a meta-command that couldn't be done, until it's changed.
    property bool rejected: false
    // Edits, like delete line, by the keys set for them on the Keybindings page; kept here, so a key press doesn't
    // read the settings.
    readonly property var edits: Keybindings.edits
    // While it's set, Enter signals held in place of submitting, like while voice input listens, which sends the input
    // once what was said is in it.
    property bool holdEnter: false
    signal submitted(string text)
    signal held()
    signal escaped()
    signal copyElsewhere()
    padding: 12
    wrapMode: TextEdit.Wrap
    // A pasted tab is as wide as the four spaces Tab puts in.
    tabStopDistance: Math.round(fourSpaces.advanceWidth)

    TextMetrics {
        id: fourSpaces
        font: input.font
        text: "    "
    }

    background: Rectangle {
        color: Theme.base
        // The default mode keeps to the plain border; others are dimmed, so they show the mode without drawing the eye.
        border.color: input.rejected ? Theme.red : input.mode === "" ? Theme.border : Qt.rgba(input.modeColor.r, input.modeColor.g, input.modeColor.b, 0.5 * input.pulse)
        radius: 12
    }

    // Grey and two pixels wide, a little thicker than the platform's; a delegate has to blink itself.
    cursorDelegate: Item {
        id: cursor
        visible: input.cursorVisible

        // Centered on the gap between characters, so inside a word it doesn't merge into the next letter.
        // It fills whole device pixels, or with fractional scaling it would be one wider in some places than others.
        Rectangle {
            readonly property real ratio: cursor.Window.window ? cursor.Window.window.devicePixelRatio : 1
            // The cursor's place in the window, which is what lines up with device pixels.
            readonly property real sceneX: input.mapToItem(null, cursor.x, 0).x
            x: Math.round((sceneX - width / 2) * ratio) / ratio - sceneX
            width: Math.round(2 * ratio) / ratio
            height: parent.height
            color: Theme.muted
        }

        Connections {
            target: input
            // Typing or moving shows the cursor at once.
            function onCursorPositionChanged() {
                cursor.opacity = 1;
                blink.restart();
            }
        }

        Timer {
            id: blink
            running: cursor.visible && interval > 0
            repeat: true
            interval: Qt.styleHints.cursorFlashTime / 2
            onTriggered: cursor.opacity = cursor.opacity ? 0 : 1
            onRunningChanged: cursor.opacity = 1
        }
    }

    SequentialAnimation on pulse {
        running: input.modePulsing
        loops: Animation.Infinite
        onRunningChanged: if (!running) input.pulse = 1
        NumberAnimation { to: 0.4; duration: 3000; easing.type: Easing.InOutSine }
        NumberAnimation { to: 1; duration: 3000; easing.type: Easing.InOutSine }
    }

    // Sits on the bottom border, cutting it like a legend, with its text aligned to the input's.
    Label {
        id: modeLabel
        x: input.leftPadding - leftPadding
        y: input.height - height / 2
        leftPadding: 4
        rightPadding: 4
        visible: input.mode !== ""
        text: input.mode
        // Only the text fades, so the backing still cuts the border.
        color: Qt.rgba(input.modeColor.r, input.modeColor.g, input.modeColor.b, input.pulse)
        font.bold: true
        background: Rectangle {
            color: Theme.base
        }
    }

    // While stepping through history, lists the entries above the input, newest at the bottom, with the current one raised.
    Popup {
        id: historyBox
        readonly property bool browsing: !!input.history && input.history.position < input.history.entries.length
        readonly property real rowHeight: Math.ceil(metrics.height) + 8
        visible: browsing && input.activeFocus
        closePolicy: Popup.NoAutoClose
        y: -height - 6
        width: input.width
        contentHeight: Math.min(list.contentHeight, 8 * rowHeight)
        padding: 4

        background: Rectangle {
            color: Theme.surface
            border.color: Theme.border
            radius: 12
        }

        FontMetrics {
            id: metrics
            font: input.font
        }

        ListView {
            id: list
            anchors.fill: parent
            clip: true
            model: input.history ? input.history.entries : []
            currentIndex: input.history ? input.history.position : -1
            onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
            ScrollBar.vertical: ScrollBar {}

            delegate: Label {
                id: row
                required property string modelData
                required property int index
                width: ListView.view.width
                height: historyBox.rowHeight
                // Lines the text up with the input's.
                leftPadding: input.leftPadding - historyBox.leftPadding
                rightPadding: 8
                verticalAlignment: Text.AlignVCenter
                text: modelData.replace(/\n/g, " ↵ ")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: ListView.isCurrentItem ? Theme.text : Theme.muted

                background: Rectangle {
                    radius: 8
                    color: row.ListView.isCurrentItem ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : "transparent"
                }

                TapHandler {
                    onTapped: input.fill(input.history.choose(row.index))
                }
            }
        }
    }

    // The rest of the only completion, greyed out after the cursor, for Tab to take.
    Text {
        x: input.cursorRectangle.x
        y: input.cursorRectangle.y
        visible: !!input.completion && input.cursorPosition === input.length && !completionBox.visible
        text: input.completion ? input.completion.ghost : ""
        textFormat: Text.PlainText
        font: input.font
        color: Theme.muted
    }

    CompletionBox {
        id: completionBox
        input: input
        options: input.completion ? input.completion.options : []
        onPicked: index => input.completion.pick(index)
    }

    onTextChanged: {
        input.rejected = false;
        if (input.completion)
            input.completion.changed(input.text, input.cursorPosition);
    }
    onCursorPositionChanged: if (input.completion) input.completion.changed(input.text, input.cursorPosition)

    Connections {
        target: input.completion ?? null

        function onReplace(text, cursor) {
            input.text = text;
            input.cursorPosition = cursor;
        }
    }

    function submit() {
        const text = input.text;
        input.clear();
        input.submitted(text);
    }

    function fill(text) {
        input.text = text;
        input.cursorPosition = text.length;
    }

    // Puts back a meta-command that couldn't be done, like /rename with no name, to fix.
    function reject(text) {
        input.fill(text);
        input.rejected = true;
    }

    // Puts text in at the cursor as a word of its own, like a path picked from the status bar.
    function insertText(text) {
        const position = input.cursorPosition;
        const word = (/^$|\s$/.test(input.getText(0, position)) ? "" : " ") + text + " ";
        input.insert(position, word);
        input.cursorPosition = position + word.length;
        input.forceActiveFocus();
    }

    // Up and Down only recall from the edge lines, so they still move the cursor inside a multi-line entry.
    function atFirstLine() {
        return input.cursorRectangle.y === input.positionToRectangle(0).y;
    }

    function atLastLine() {
        return input.cursorRectangle.y === input.positionToRectangle(input.length).y;
    }

    function recall(entry) {
        if (entry !== input.text)
            input.fill(entry);
    }

    // The selection stays on the text it was on, with the cursor at the same end; see editing.py.
    function edit(action) {
        const anchor = input.cursorPosition === input.selectionStart ? input.selectionEnd : input.selectionStart;
        const [newAnchor, position] = Editing.edit(action, input.textDocument, anchor, input.cursorPosition);
        input.select(newAnchor, position);
    }

    Keys.onPressed: event => {
        const enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter;
        const tab = event.key === Qt.Key_Tab && !(event.modifiers & Qt.ShiftModifier);
        // Like zsh, Tab with only whitespace before it on its line indents, by four spaces, instead of completing.
        const indent = tab && /^\s*$/.test(input.getText(0, input.selectionStart).split("\n").pop());
        const edit = input.edits[Keybindings.name(event.key, event.modifiers)];
        if (edit) {
            input.edit(edit);
            event.accepted = true;
        } else if (input.takePaste && event.matches(StandardKey.Paste) && input.takePaste()) {
            event.accepted = true;
        } else if (indent) {
            const position = input.selectionStart;
            input.remove(position, input.selectionEnd);
            input.insert(position, "    ");
            input.cursorPosition = position + 4;
            event.accepted = true;
        } else if (completionBox.visible && (event.key === Qt.Key_Up || event.key === Qt.Key_Down)) {
            completionBox.step(event.key === Qt.Key_Up ? -1 : 1);
            event.accepted = true;
        } else if (completionBox.visible && (tab || (enter && !(event.modifiers & Qt.ShiftModifier)))) {
            input.completion.pick(completionBox.currentIndex);
            event.accepted = true;
        } else if (completionBox.visible && event.key === Qt.Key_Escape) {
            input.completion.dismiss();
            event.accepted = true;
        } else if (tab && input.completion) {
            input.completion.tab();
            event.accepted = true;
        } else if (enter && !(event.modifiers & Qt.ShiftModifier)) {
            if (input.holdEnter)
                input.held();
            else if (historyBox.browsing)
                input.history.reset();
            else
                input.submit();
            event.accepted = true;
        } else if (event.matches(StandardKey.Copy) && input.selectedText === "") {
            input.copyElsewhere();
            event.accepted = true;
        } else if (event.key === Qt.Key_Escape) {
            if (historyBox.browsing)
                input.fill(input.history.cancel());
            else
                input.escaped();
            event.accepted = true;
        } else if (event.key === Qt.Key_Up && event.modifiers === Qt.NoModifier && input.history && input.atFirstLine()) {
            input.recall(input.history.older(input.text));
            event.accepted = true;
        } else if (event.key === Qt.Key_Down && event.modifiers === Qt.NoModifier && input.history && input.atLastLine()) {
            input.recall(input.history.newer(input.text));
            event.accepted = true;
        }
    }
}
