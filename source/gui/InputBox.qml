import QtQuick
import QtQuick.Controls

TextArea {
    id: inputBox
    property string mode
    property var history
    property var completion
    property var takePaste: null
    property string modeStyle: ""
    readonly property color modeColor: modeStyle !== "" ? Theme[modeStyle] ?? Theme.get_color(modeStyle) : Theme.accent2
    property bool rejected: false
    readonly property var edits: Keymap.edits
    // While set, Enter signals held instead of submitting. Voice input sets it while it listens, to send the input
    // once what was said is in it.
    property bool holdEnter: false
    // The font for meta-commands, code and the ghost text that completes them: the code font when the input is prose.
    property font codeFont: font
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
        font: inputBox.font
        text: "    "
    }

    background: Rectangle {
        color: Theme.base
        // The default mode keeps the plain border. Others get their color, dimmed so it doesn't draw the eye.
        border.color: inputBox.rejected ? Theme.red : inputBox.mode === "" ? Theme.border : Qt.rgba(inputBox.modeColor.r, inputBox.modeColor.g, inputBox.modeColor.b, 0.5)
        radius: 12
    }

    // Grey and two pixels wide, a little thicker than the platform's; a delegate has to blink itself.
    cursorDelegate: Item {
        id: cursor
        visible: inputBox.cursorVisible

        // Centered on the gap between characters, so inside a word it doesn't merge into the next letter.
        // It fills whole device pixels, or with fractional scaling it would be one wider in some places than others.
        Rectangle {
            readonly property real ratio: cursor.Window.window ? cursor.Window.window.devicePixelRatio : 1
            // The cursor's place in the window, which is what lines up with device pixels.
            readonly property real sceneX: inputBox.mapToItem(null, cursor.x, 0).x
            x: Math.round((sceneX - width / 2) * ratio) / ratio - sceneX
            width: Math.round(2 * ratio) / ratio
            height: parent.height
            color: Theme.muted
        }

        Connections {
            target: inputBox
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

    // Sits on the bottom border, cutting it like a legend, with its text aligned to the input's.
    Label {
        id: modeLabel
        x: inputBox.leftPadding - leftPadding
        y: inputBox.height - height / 2
        leftPadding: 4
        rightPadding: 4
        visible: inputBox.mode !== ""
        text: inputBox.mode
        color: inputBox.modeColor
        font.bold: true
        background: Rectangle {
            color: Theme.base
        }
    }

    // The rest of the only completion, greyed out after the cursor, for Tab to take.
    Text {
        x: inputBox.cursorRectangle.x
        y: inputBox.cursorRectangle.y
        visible: !!inputBox.completion && inputBox.cursorPosition === inputBox.length
        text: inputBox.completion ? inputBox.completion.ghost : ""
        textFormat: Text.PlainText
        font: inputBox.codeFont
        color: Theme.muted
    }

    // Lists the history entries above the input, newest last: those found for the typed text, unless in a mode like AI,
    // and while stepping through them, with the current one raised.
    Popup {
        id: historyBox
        readonly property bool browsing: !!inputBox.history && inputBox.history.position < inputBox.history.entries.length
        readonly property real rowHeight: Math.ceil(metrics.height) + 8
        visible: (browsing || (inputBox.mode === "" && !!inputBox.history && inputBox.history.suggesting)) && inputBox.activeFocus && !completionBox.visible
        closePolicy: Popup.NoAutoClose
        y: -height - 6
        width: inputBox.width
        contentHeight: Math.min(list.contentHeight, 8 * rowHeight)
        padding: 4

        background: Rectangle {
            color: Theme.surface
            border.color: Theme.border
            radius: 12
        }

        FontMetrics {
            id: metrics
            font: inputBox.font
        }

        ListView {
            id: list
            anchors.fill: parent
            clip: true
            model: inputBox.history ? inputBox.history.entries : []
            currentIndex: historyBox.browsing ? inputBox.history.position : -1
            onModelChanged: list.follow()
            onCurrentIndexChanged: list.follow()
            ScrollBar.vertical: ScrollBar {}

            // Shows the current entry, or the newest ones when not stepping through them. A new model makes its first
            // entry current, so only browsing tells whether one is.
            function follow() {
                if (historyBox.browsing)
                    list.positionViewAtIndex(list.currentIndex, ListView.Contain);
                else
                    list.positionViewAtEnd();
            }

            delegate: Label {
                id: row
                required property string modelData
                required property int index
                readonly property bool raised: ListView.isCurrentItem && historyBox.browsing
                width: ListView.view.width
                height: historyBox.rowHeight
                // Lines the text up with the input's.
                leftPadding: inputBox.leftPadding - historyBox.leftPadding
                rightPadding: 8
                verticalAlignment: Text.AlignVCenter
                text: modelData.replace(/\n/g, " ↵ ")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: row.raised ? Theme.text : Theme.muted

                background: Rectangle {
                    radius: 8
                    color: row.raised ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : "transparent"
                }

                TapHandler {
                    onTapped: inputBox.fill(inputBox.history.pick(row.index))
                }
            }
        }
    }

    CompletionBox {
        id: completionBox
        input: inputBox
        options: inputBox.completion ? inputBox.completion.options : []
        onPicked: index => inputBox.completion.pick(index)
    }

    onHistoryChanged: if (inputBox.history) inputBox.history.search(inputBox.text)
    onTextChanged: {
        inputBox.rejected = false;
        if (inputBox.history && !historyBox.browsing)
            inputBox.history.search(inputBox.text);
        if (inputBox.completion)
            inputBox.completion.on_input_changed(inputBox.text, inputBox.cursorPosition);
    }
    onCursorPositionChanged: if (inputBox.completion) inputBox.completion.on_input_changed(inputBox.text, inputBox.cursorPosition)

    Connections {
        target: inputBox.completion ?? null

        function onReplace_requested(text, cursor) {
            inputBox.text = text;
            inputBox.cursorPosition = cursor;
        }
    }

    function submit() {
        const text = inputBox.text;
        inputBox.clear();
        inputBox.submitted(text);
    }

    function fill(text) {
        inputBox.text = text;
        inputBox.cursorPosition = text.length;
    }

    // Puts back a meta-command that couldn't be done, like /name without a name, to fix.
    function reject(text) {
        inputBox.fill(text);
        inputBox.rejected = true;
    }

    // Puts text in at the cursor as a word of its own, like a path picked from the status bar.
    function insertText(text) {
        const position = inputBox.cursorPosition;
        const word = (/^$|\s$/.test(inputBox.getText(0, position)) ? "" : " ") + text + " ";
        inputBox.insert(position, word);
        inputBox.cursorPosition = position + word.length;
        inputBox.forceActiveFocus();
    }

    // Up and Down only recall from the edge lines, so they still move the cursor inside a multi-line entry.
    function isAtFirstLine() {
        return inputBox.cursorRectangle.y === inputBox.positionToRectangle(0).y;
    }

    function isAtLastLine() {
        return inputBox.cursorRectangle.y === inputBox.positionToRectangle(inputBox.length).y;
    }

    function recall(entry) {
        if (entry !== inputBox.text)
            inputBox.fill(entry);
    }

    // The selection stays on the text it was on, with the cursor at the same end; see editing.py.
    function edit(action) {
        const anchor = inputBox.cursorPosition === inputBox.selectionStart ? inputBox.selectionEnd : inputBox.selectionStart;
        const [newAnchor, position] = Editing.edit(action, inputBox.textDocument, anchor, inputBox.cursorPosition);
        inputBox.select(newAnchor, position);
    }

    Keys.onPressed: event => {
        const enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter;
        const tab = event.key === Qt.Key_Tab && !(event.modifiers & Qt.ShiftModifier);
        // Like zsh, Tab with only whitespace before it on its line indents, by four spaces, instead of completing.
        const indent = tab && /^\s*$/.test(inputBox.getText(0, inputBox.selectionStart).split("\n").pop());
        const edit = inputBox.edits[Keymap.describe_key(event.key, event.modifiers)];
        if (edit) {
            inputBox.edit(edit);
            event.accepted = true;
        } else if (inputBox.takePaste && event.matches(StandardKey.Paste) && inputBox.takePaste()) {
            event.accepted = true;
        } else if (indent) {
            const position = inputBox.selectionStart;
            inputBox.remove(position, inputBox.selectionEnd);
            inputBox.insert(position, "    ");
            inputBox.cursorPosition = position + 4;
            event.accepted = true;
        } else if (completionBox.visible && (event.key === Qt.Key_Up || event.key === Qt.Key_Down)) {
            completionBox.step(event.key === Qt.Key_Up ? -1 : 1);
            event.accepted = true;
        } else if (completionBox.visible && (tab || (enter && !(event.modifiers & Qt.ShiftModifier)))) {
            inputBox.completion.pick(completionBox.currentIndex);
            event.accepted = true;
        } else if (completionBox.visible && event.key === Qt.Key_Escape) {
            inputBox.completion.dismiss();
            event.accepted = true;
        } else if (tab && inputBox.completion) {
            inputBox.completion.on_tab_pressed();
            event.accepted = true;
        } else if (enter && !(event.modifiers & Qt.ShiftModifier)) {
            if (inputBox.holdEnter)
                inputBox.held();
            else if (historyBox.browsing)
                inputBox.history.reset();
            else
                inputBox.submit();
            event.accepted = true;
        } else if (event.matches(StandardKey.Copy) && inputBox.selectedText === "") {
            inputBox.copyElsewhere();
            event.accepted = true;
        } else if (event.key === Qt.Key_Escape) {
            if (historyBox.browsing)
                inputBox.fill(inputBox.history.cancel());
            else if (historyBox.visible)
                inputBox.history.reset();
            else
                inputBox.escaped();
            event.accepted = true;
        } else if (event.key === Qt.Key_Up && event.modifiers === Qt.NoModifier && inputBox.history && inputBox.isAtFirstLine()) {
            inputBox.recall(inputBox.history.go_older(inputBox.text));
            event.accepted = true;
        } else if (event.key === Qt.Key_Down && event.modifiers === Qt.NoModifier && inputBox.history && inputBox.isAtLastLine()) {
            inputBox.recall(inputBox.history.go_newer(inputBox.text));
            event.accepted = true;
        }
    }
}
