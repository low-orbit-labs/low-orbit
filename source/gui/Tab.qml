import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

FocusScope {
    id: tab
    required property var session
    property Block selection: null
    // Whether the window's find popup is open for this tab, and its text. Both are kept while another tab shows.
    property bool finding: false
    property string findText: ""
    // Whether the find popup has the keys. The window sets it.
    property bool findFocused: false
    // The search that finds the find popup's text, for the popup to step through and count.
    readonly property alias matches: search
    onFindingChanged: if (!finding) focusInput()
    // The app's popups for the status bar. Empty if it has none.
    property url statusBarPopups
    // The app's other popups, which the session opens by action, as {action: QML file}, like the terminal's for /ssh.
    property var popupFiles: ({})
    // The input box, which an app's popup can open above, like the harness's /btw answer.
    readonly property Item input: inputBox
    // Prose, like a chat's, holds at most 140 characters a line, in a column down the middle with the input box; a
    // terminal's output fills the width.
    readonly property real lineWidth: tab.session.prose ? 140 * metrics.advanceWidth("M") + sizer.leftPadding
        + sizer.rightPadding : Infinity
    // The font of the blocks and the input.
    readonly property font textFont: tab.session.prose ? Fonts.prose : Fonts.font
    signal openPage(string kind)
    // Asks for a new tab that opens the target, like a saved chat.
    signal openTab(url target)

    function select(block) {
        if (selection && selection !== block)
            selection.deselect();
        selection = block;
        inputBox.deselect();
    }

    function focusInput() {
        (tab.session.running ? programKeys : inputBox).forceActiveFocus();
    }

    // Opens a status bar popup from its keybinding, or closes it if it's open.
    function togglePopup(action) {
        statusBar.openAction(action, "");
    }

    // Starts voice input for the tab, or stops it. What was said goes into the tab's input.
    function toggleVoice() {
        Voice.toggle(tab.session);
        inputBox.forceActiveFocus();
    }

    // Runs a meta-command from its keybinding. One that needs an argument, like /name, goes in the input box instead.
    function runCommand(name) {
        const text = Metacommands.press(tab.session, name);
        if (text !== "") {
            inputBox.fill(text);
            inputBox.forceActiveFocus();
        }
    }

    // Scrolls the search's current match to the middle, unless it's in view already.
    function showMatch() {
        // While it scrolls, the view mustn't follow output to the end.
        blockList.following = false;
        if (!blockList.itemAtIndex(search.row))
            blockList.positionViewAtIndex(search.row, ListView.Contain);
        const match = blockList.itemAtIndex(search.row).getRectAt(search.field, search.start);
        if (match.y < blockList.contentY || match.y + match.height > blockList.contentY + blockList.height) {
            const end = blockList.originY + blockList.contentHeight - blockList.height;
            blockList.contentY = Math.max(blockList.originY, Math.min(match.y + (match.height - blockList.height) / 2, end));
        }
        blockList.following = blockList.atYEnd;
    }

    // Scrolls to the block before (step -1) or after (step 1) the one at the top of the view.
    function scrollToBlock(step) {
        const top = blockList.contentY;
        let index = blockList.indexAt(0, top);
        // Between two blocks, the one below.
        if (index < 0)
            index = blockList.indexAt(0, top + blockList.spacing);
        if (index < 0)
            return;
        const offset = blockList.itemAtIndex(index).y - top;
        // Up from partway through a block goes to its own top, and down from between two to the one below.
        if (step < 0 ? offset > -1 : offset < 1)
            index += step;
        blockList.following = false;
        // At the end, the last blocks can't come to the top, so down stays there.
        if (index >= blockList.count || (step > 0 && blockList.atYEnd))
            blockList.positionViewAtEnd();
        else
            blockList.positionViewAtIndex(Math.max(0, index), ListView.Beginning);
        blockList.following = blockList.atYEnd;
    }

    function scrollToTop() {
        blockList.following = false;
        blockList.positionViewAtBeginning();
        blockList.following = blockList.atYEnd;
    }

    function scrollToBottom() {
        blockList.positionViewAtEnd();
        blockList.following = true;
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
            boundsBehavior: Flickable.StopAtBounds
            // Whether the view follows output as it grows. It stops when scrolled up and resumes at the end.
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
                // For the roles only some sessions' blocks have, like the buttons of a chat's messages and replies.
                required property var model
                required property string command
                required property string output
                // The command's exit status, or -1 while it runs and -2 while it waits for the one before it.
                required property int status
                readonly property bool running: status === -1
                readonly property bool waiting: status === -2
                // How long the command has taken, as the session words it, counting while it runs; empty at first.
                required property string duration
                readonly property real lineWidth: Math.min(width, tab.lineWidth)
                width: ListView.view.width
                leftPadding: (width - lineWidth) / 2
                spacing: 4

                // The rectangle of the text at a position in one of its fields, in the list content's coordinates.
                function getRectAt(field, position) {
                    return (field === "command" ? commandBlock : outputBlock).getRectAt(position, blockList.contentItem);
                }

                // A labeled line above a block. The chat puts one above its first message after it was compacted.
                RowLayout {
                    width: entry.lineWidth
                    visible: (entry.model.divider ?? "") !== ""
                    spacing: 8

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }

                    Label {
                        text: entry.model.divider ?? ""
                        color: Theme.muted
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                }

                Block {
                    id: commandBlock
                    width: entry.lineWidth
                    onSelected: tab.select(commandBlock)
                    // An error with no command, like the AI failing, has only its output block.
                    visible: entry.command !== "" || attachments.length > 0
                    text: entry.command
                    attachments: entry.model.attachments ?? []
                    // Grey while it waits for the one before it.
                    palette.windowText: entry.waiting ? Theme.muted : Theme.text
                    markdown: tab.session.prose ?? false
                    textFont: tab.textFont
                    note: entry.duration
                    stoppable: entry.running
                    onStop: tab.session.stop()
                    actions: entry.model.command_actions ?? []
                    onButtonClicked: name => tab.session.click_block_button(name, entry.index)
                    query: search.query
                    currentMatch: search.row === entry.index && search.field === "command" ? search.start : -1
                }

                Block {
                    id: outputBlock
                    width: entry.lineWidth
                    onSelected: tab.select(outputBlock)
                    // A command that prints nothing, like cd, has no output block.
                    visible: entry.output !== ""
                    text: entry.output
                    // Output wraps at the edge, as a terminal does, so its columns line up; prose, like a chat's
                    // replies, wraps at words.
                    wrapMode: tab.session.prose ? Text.WrapAtWordBoundaryOrAnywhere : Text.WrapAnywhere
                    // The session gives output as rich text, with the colors that programs print.
                    textFormat: Text.RichText
                    textFont: tab.textFont
                    codeButtons: tab.session.prose ?? false
                    boxed: false
                    // A chat's replies have no line down their side, unless one failed.
                    edge: entry.status > 0 ? Theme.red : tab.session.prose ? "transparent"
                        : entry.status < 0 ? Theme.border : Theme.green
                    actions: entry.model.output_actions ?? []
                    // Only some sessions note something on their output, like the tokens a chat's reply used.
                    note: entry.model.output_note ?? ""
                    onButtonClicked: name => tab.session.click_block_button(name, entry.index)
                    query: search.query
                    currentMatch: search.row === entry.index && search.field === "output" ? search.start : -1
                }
            }
        }

        // The next message's attachments, for a session that takes them, each with a button that removes it.
        Flow {
            Layout.fillWidth: true
            Layout.maximumWidth: tab.lineWidth
            Layout.alignment: Qt.AlignHCenter
            Layout.leftMargin: 8
            Layout.rightMargin: 8
            Layout.topMargin: 8
            spacing: 6
            visible: (tab.session.attachments?.chips ?? []).length > 0

            Repeater {
                model: tab.session.attachments?.chips ?? []

                AttachmentChip {
                    required property var modelData
                    required property int index
                    name: modelData.name
                    icon: modelData.icon
                    removable: true
                    onRemoved: tab.session.attachments.detach(index)
                }
            }
        }

        InputBox {
            id: inputBox
            font: tab.textFont
            codeFont: tab.session.prose ? Fonts.code : Fonts.font
            Layout.fillWidth: true
            Layout.maximumWidth: tab.lineWidth
            Layout.alignment: Qt.AlignHCenter
            Layout.margins: 8
            // Not in a transcript, like a harness subagent's, which only shows its work.
            visible: !tab.session.interactive && !(tab.session.read_only ?? false)
            rightPadding: micButton.width + 12 + (attachButton.visible ? attachButton.width + 6 : 0)
                + (stopButton.visible ? stopButton.width + 6 : 0)
            takePaste: tab.session.attachments?.paste ?? null
            // Not while finding, so a command ending doesn't take the keys from the find popup.
            focus: !tab.session.running && !tab.findFocused
            mode: tab.session.mode
            modeStyle: tab.session.mode_style ?? ""
            history: tab.session.history
            completion: metacommandCompletion
            // Meta-commands, like /name, are the same in every app. Anything else goes to the session. A meta-command
            // that fails stays in the input, outlined red, and a popup says why.
            onSubmitted: text => {
                const result = Metacommands.run(tab.session, text);
                if (result === "other")
                    tab.session.send_input(text);
                else if (result === "failed")
                    inputBox.reject(text);
            }
            // While voice input listens for the tab or hears what was said, Enter sends the input once the words are in
            // it, and Escape drops them.
            holdEnter: micButton.voiceState !== ""
            onHeld: Voice.send()
            onEscaped: micButton.voiceState !== "" ? Voice.cancel() : tab.session.cancel_request()
            onCopyElsewhere: if (tab.selection) tab.selection.copySelection()
            Component.onCompleted: tab.session.highlight(textDocument)

            // Stops the session while it works, if it can be stopped, like the harness's agent. Codicons' debug-stop,
            // before the paperclip.
            ToolButton {
                id: stopButton
                anchors.right: attachButton.visible ? attachButton.left : micButton.left
                anchors.rightMargin: 2
                anchors.bottom: parent.bottom
                anchors.bottomMargin: (inputBox.topPadding + inputBox.bottomPadding + inputBox.cursorRectangle.height - height) / 2
                visible: tab.session.stoppable ?? false
                // The input's font may be prose's, which has no icons.
                font: Fonts.font
                padding: 4
                implicitWidth: implicitHeight
                focusPolicy: Qt.NoFocus
                text: "\uead7"
                palette.buttonText: hovered ? Theme.red : Theme.muted
                ToolTip.text: "Stop"
                ToolTip.visible: hovered
                ToolTip.delay: 500
                onClicked: tab.session.stop()

                background: Rectangle {
                    visible: stopButton.hovered
                    color: Theme.surface
                    radius: 8
                }
            }

            // Font Awesome's paperclip, before the microphone.
            ToolButton {
                id: attachButton
                anchors.right: micButton.left
                anchors.rightMargin: 2
                anchors.bottom: parent.bottom
                anchors.bottomMargin: (inputBox.topPadding + inputBox.bottomPadding + inputBox.cursorRectangle.height - height) / 2
                visible: tab.session.attachments !== undefined
                font: Fonts.font
                padding: 4
                implicitWidth: implicitHeight
                focusPolicy: Qt.NoFocus
                text: "\uf0c6"
                palette.buttonText: hovered ? Theme.text : Theme.muted
                ToolTip.text: "Attach files"
                ToolTip.visible: hovered
                ToolTip.delay: 500
                onClicked: fileDialog.open()

                background: Rectangle {
                    visible: attachButton.hovered
                    color: Theme.surface
                    radius: 8
                }
            }

            // Voice input, Codicons' mic, at the end of the last line. It's filled and red while listening for the tab,
            // and pulses until what was said is in the input. After a failure it's red too, with the reason as its tip.
            ToolButton {
                id: micButton
                readonly property bool mine: Voice.owner === tab.session
                readonly property string voiceState: mine ? Voice.state : ""
                readonly property string problem: mine && Voice.state === "" ? Voice.problem : ""
                anchors.right: parent.right
                anchors.rightMargin: 6
                anchors.bottom: parent.bottom
                anchors.bottomMargin: (inputBox.topPadding + inputBox.bottomPadding + inputBox.cursorRectangle.height - height) / 2
                font: Fonts.font
                padding: 4
                implicitWidth: implicitHeight
                focusPolicy: Qt.NoFocus
                text: voiceState === "listening" ? "\uec1c" : "\uec12"
                palette.buttonText: voiceState === "listening" || problem !== "" ? Theme.red : hovered ? Theme.text : Theme.muted
                ToolTip.text: problem ? Markdown.render(problem) : voiceState === "listening" ? "Stop listening"
                    : voiceState === "hearing" ? "Hearing what was said…" : "Voice input"
                ToolTip.visible: hovered
                ToolTip.delay: 500
                onClicked: tab.toggleVoice()

                SequentialAnimation on opacity {
                    running: micButton.voiceState !== ""
                    loops: Animation.Infinite
                    onRunningChanged: if (!running) micButton.opacity = 1
                    NumberAnimation { to: 0.4; duration: 700; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1; duration: 700; easing.type: Easing.InOutSine }
                }

                background: Rectangle {
                    visible: micButton.hovered
                    color: Theme.surface
                    radius: 8
                }
            }
        }

        StatusBar {
            id: statusBar
            Layout.fillWidth: true
            status: tab.session.status
            pickedBackend: tab.session.picked_backend
            pickedAssistantBackend: tab.session.picked_assistant_backend ?? null
            popups: tab.statusBarPopups
            onOpenPage: kind => tab.openPage(kind)
            onRunCommand: command => tab.session.run(command)
            onInsertText: text => inputBox.insertText(text)
            onOpenTab: target => tab.openTab(target)
            onPressCommand: name => tab.runCommand(name)
            onPopupClosed: tab.focusInput()
        }
    }

    // The session's buttons in an empty tab, each {name, icon, tip, style}. They're placed by x and y because the
    // blocks are in a layout and can't be anchored to.
    Row {
        x: blockList.x + blockList.width - width
        y: blockList.y
        visible: blockList.count === 0

        Repeater {
            model: tab.session.buttons ?? []

            ToolButton {
                id: button
                required property var modelData
                implicitWidth: implicitHeight
                focusPolicy: Qt.NoFocus
                text: modelData.icon
                palette.buttonText: modelData.style ? Theme[modelData.style] : hovered ? Theme.text : Theme.muted
                ToolTip.text: modelData.tip
                ToolTip.visible: hovered
                ToolTip.delay: 500
                onClicked: tab.session.click(modelData.name)

                background: Rectangle {
                    color: button.hovered ? Theme.surface : "transparent"
                    radius: 8
                }
            }
        }
    }

    // Codicons' arrow-down, over the blocks' corner while the view isn't following output at the end.
    ToolButton {
        id: bottomButton
        parent: blockList
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 16
        visible: !blockList.following
        padding: 8
        implicitWidth: implicitHeight
        focusPolicy: Qt.NoFocus
        text: "\uea9a"
        ToolTip.text: "Jump to bottom"
        ToolTip.visible: hovered
        ToolTip.delay: 500
        onClicked: tab.scrollToBottom()

        contentItem: Item {
            implicitWidth: arrow.implicitHeight
            implicitHeight: arrow.implicitHeight

            // Centered by the arrow's own outline, since the font sits it off the middle of its line.
            Text {
                id: arrow
                x: Math.round((parent.width - outline.tightBoundingRect.width) / 2 - outline.tightBoundingRect.x)
                y: Math.round((parent.height - outline.tightBoundingRect.height) / 2 - outline.tightBoundingRect.y
                    - arrow.baselineOffset)
                text: bottomButton.text
                font: bottomButton.font
                color: bottomButton.hovered ? Theme.text : Theme.muted
            }

            TextMetrics {
                id: outline
                font: bottomButton.font
                text: bottomButton.text
            }
        }

        background: Rectangle {
            color: bottomButton.hovered ? Theme.border : Theme.surface
            border.color: Theme.border
            radius: height / 2
        }
    }

    // While a command runs, keys go to it, but Ctrl+C only copies; the stop button interrupts.
    Item {
        id: programKeys
        focus: !!tab.session.running && !tab.findFocused
        Keys.onPressed: event => {
            // Ctrl+C with Shift or Alt would still interrupt, so those aren't sent either.
            if (event.key !== Qt.Key_C || !(event.modifiers & Qt.ControlModifier))
                tab.session.press_key(event.key, event.modifiers, event.text);
            else if (event.matches(StandardKey.Copy) && tab.selection)
                tab.selection.copySelection();
            event.accepted = true;
        }
    }

    // Meta-commands complete in every tab. A session that completes the rest of its input, like the terminal's, gives
    // its own completion.
    MetacommandCompletion {
        id: metacommandCompletion
        session: tab.session.completion ?? null
    }

    // Finds the find popup's text in the blocks while it's open for the tab.
    Search {
        id: search
        blocks: tab.session.blocks
        query: tab.finding ? tab.findText : ""
        onMoved: tab.showMatch()
    }

    // An empty block, never shown, to measure the room a block leaves for its output.
    Block {
        id: sizer
        visible: false
        width: Math.min(blockList.width, tab.lineWidth)
        text: ""
        boxed: false
    }

    FileDialog {
        id: fileDialog
        title: "Attach files"
        fileMode: FileDialog.OpenFiles
        onAccepted: tab.session.attachments.attach(selectedFiles)
    }

    // A folder a session asks for, like the harness's for /add-dir.
    FolderDialog {
        id: folderDialog
        onAccepted: tab.session.on_folder_picked(selectedFolder)
    }

    // Files dropped on a tab whose session takes attachments, like the chat's, are attached to its next message.
    DropArea {
        id: dropArea
        anchors.fill: parent
        enabled: tab.session.attachments !== undefined
        onEntered: drag => drag.accepted = drag.hasUrls
        onDropped: drop => {
            tab.session.attachments.attach(drop.urls);
            drop.acceptProposedAction();
        }
    }

    Rectangle {
        anchors.fill: parent
        visible: dropArea.containsDrag
        color: Qt.rgba(Theme.base.r, Theme.base.g, Theme.base.b, 0.85)
        border.color: Theme.accent
        border.width: 2
        radius: 12

        Label {
            anchors.centerIn: parent
            text: "Drop files to attach them"
            color: Theme.text
        }
    }

    FontMetrics {
        id: metrics
        font: sizer.font
    }

    // The app's other popups, made from popupFiles, as {action: popups}. Each is given the tab and has open(), and
    // closing one gives the input the keys back. They're made here rather than by a Repeater, whose items outlive the
    // tab and would call focusInput() after it's gone.
    readonly property var appPopups: ({})
    Component.onCompleted: {
        for (const action in tab.popupFiles) {
            const popups = Qt.createComponent(tab.popupFiles[action]).createObject(tab, { tab: tab });
            for (const each of popups.data) {
                if (each instanceof Popup)
                    each.closed.connect(tab.focusInput);
            }
            appPopups[action] = popups;
        }
    }

    // A question a session asks, like the harness's about undoing the changes a rewind drops.
    ConfirmDialog {
        id: questionDialog
    }

    // Why the session couldn't do a meta-command, like the harness's /git with no changes.
    ErrorPopup {
        id: errorPopup
        onClosed: tab.focusInput()
    }

    Connections {
        target: tab.session
        // Only some sessions ask to open a tab, like the chat's for a fork, or a status bar popup, like its /resume.
        ignoreUnknownSignals: true

        function onError_popup_requested(reason) {
            errorPopup.show(reason);
        }

        function onFill_requested(text) {
            inputBox.fill(text);
        }

        function onOpen_requested(target) {
            tab.openTab(target);
        }

        function onPick_files_requested() {
            fileDialog.open();
        }

        function onPick_folder_requested(title) {
            folderDialog.title = title;
            folderDialog.open();
        }

        function onPopup_requested(action, query) {
            if (action in tab.appPopups)
                tab.appPopups[action].open();
            else
                statusBar.openAction(action, query);
        }

        // As {name, text, button, other}; the answer goes back by the question's name, as "button" or "other".
        function onAnswer_requested(question) {
            const session = tab.session;
            questionDialog.ask(question, () => session.answer(question.name, "button"),
                question.other ? () => session.answer(question.name, "other") : null);
        }
    }

    // What voice input heard for the tab goes in at the cursor, and is sent if Enter was pressed.
    Connections {
        target: Voice

        function onHeard(owner, text, send) {
            if (owner !== tab.session)
                return;
            if (text !== "")
                inputBox.insertText(text);
            if (send)
                inputBox.submit();
        }

        function onListening_failed(owner, error) {
            if (owner === tab.session)
                errorPopup.show(error);
        }
    }
}
