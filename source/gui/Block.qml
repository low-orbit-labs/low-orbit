import QtQuick
import QtQuick.Controls

// A block of text, such as a command or what it printed. Hovering over it shows a button that copies it.
Frame {
    id: block
    required property string text
    property int wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    property int textFormat: Text.PlainText
    // Its buttons and notes keep the block's font.
    property font textFont: font
    // Output isn't boxed: it has only a line down its left side, colored by edge.
    property bool boxed: true
    property color edge: Theme.border
    // A note on the block, as the session words it: on a command, how long it has taken, shown on its bottom border; on
    // output, something like the tokens a chat's reply used, shown at the right of its buttons' row. While empty,
    // nothing is.
    property string note: ""
    // Whether the block's command is running and can be killed, which shows a button on its bottom border that signals kill.
    property bool killable: false
    // What the tab's search marks in the text, and where its current match starts, or -1 if it's in another block.
    property string query: ""
    property int currentMatch: -1
    // The block's buttons besides copy, each {name, icon, tip, shown, style}; clicking one signals act with its name.
    // One that's shown shows all the time.
    property var actions: []
    readonly property bool actionRow: !boxed && actions.length > 0
    // Whether each code block in its rich text, like in a chat's reply, shows a button that copies it while hovered.
    property bool codeButtons: false
    // Whether its plain text is colored as Markdown, like a chat message, as it was in the input.
    property bool markdown: false
    // Files sent with it, like a chat message's attachments, each as {name, icon}, shown as chips above its text.
    property var attachments: []
    signal kill()
    signal selected()
    signal act(string name)
    // A box keeps room below it for the half of the duration and copy button that hangs out, so nothing covers them.
    bottomInset: boxed ? Math.ceil(timing.height / 2) : 0
    bottomPadding: padding + bottomInset
    onTextChanged: label.show()

    function copySelection() {
        if (label.selectedText !== "")
            Clipboard.copy(label.getFormattedText(label.selectionStart, label.selectionEnd), block.textFormat === Text.RichText);
    }

    function deselect() {
        label.deselect();
    }

    // Where the text at a position shows, as a rectangle in item.
    function rectAt(position, item) {
        return label.mapToItem(item, label.positionToRectangle(position));
    }

    // Cuts a box's bottom border behind what sits on it: the box's color above the border, and the window's below.
    component BorderCut: Column {
        Rectangle {
            width: parent.width
            height: parent.height / 2
            color: Theme.surface
        }

        Rectangle {
            width: parent.width
            height: parent.height / 2
            color: Theme.base
        }
    }

    // A Nerd Font icon centered by what it draws. The icons spill past their character's width, so a button, which
    // centers the character, leaves them off-center in its background.
    component Icon: Item {
        id: icon
        property alias text: glyph.text
        property alias color: glyph.color
        property alias font: glyph.font
        implicitWidth: glyph.implicitWidth
        implicitHeight: glyph.implicitHeight

        Text {
            id: glyph
            // What it draws, from where its baseline starts.
            readonly property rect ink: Glyphs.ink(text, font)
            x: (icon.width - ink.width) / 2 - ink.x
            y: (icon.height - ink.height) / 2 - ink.y - baselineOffset
        }
    }

    background: Item {
        Rectangle {
            anchors.fill: parent
            visible: block.boxed
            color: Theme.surface
            border.color: Theme.border
            radius: 6
        }

        Rectangle {
            visible: !block.boxed
            width: 2
            height: parent.height
            radius: 1
            color: block.edge
        }
    }

    Item {
        width: parent.width
        implicitHeight: label.y + (label.visible ? label.implicitHeight : 0) + (block.actionRow ? copyButton.height + 4 : 0)

        Flow {
            id: chipFlow
            width: parent.width
            spacing: 6
            visible: block.attachments.length > 0

            Repeater {
                model: block.attachments

                AttachmentChip {
                    required property var modelData
                    name: modelData.name
                    icon: modelData.icon
                    color: block.boxed ? Theme.base : Theme.surface
                }
            }
        }

        TextEdit {
            id: label
            // Below the attachments; a message that's only attachments has no line of text.
            y: chipFlow.visible ? chipFlow.height + (visible ? 8 : 0) : 0
            visible: block.text !== "" || !chipFlow.visible
            // The copy button shows over output's last line, so output gets the whole width that the session sized it
            // for.
            width: parent.width
            textFormat: block.textFormat
            wrapMode: block.wrapMode
            readOnly: true
            selectByMouse: true
            activeFocusOnPress: false
            font: block.textFont
            color: block.palette.windowText
            selectionColor: block.palette.highlight
            selectedTextColor: block.palette.highlightedText
            onSelectedTextChanged: if (selectedText !== "") block.selected()
            // A link to action:name acts as its button of that name would, like a harness's call that shows its details.
            onLinkActivated: link => link.startsWith("action:") ? block.act(link.slice(7)) : Qt.openUrlExternally(link)
            Component.onCompleted: show()

            // TextEdit keeps its I-beam over a link on its own.
            HoverHandler {
                cursorShape: label.hoveredLink ? Qt.PointingHandCursor : Qt.IBeamCursor
            }

            // Setting the text clears the selection, as when a running command prints, so it's put back.
            function show() {
                const anchor = cursorPosition === selectionStart ? selectionEnd : selectionStart;
                const position = cursorPosition;
                text = block.text;
                if (anchor !== position)
                    select(anchor, position);
            }

            SearchHighlighter {
                text_document: label.textDocument
                markdown: block.markdown
                code_font: Fonts.code
                theme: Theme
                query: block.query
                current: block.currentMatch
                color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.3)
                current_color: Theme.accent2
                current_text_color: Theme.base
            }
        }

        CodeBlocks {
            id: codeBlocks
            text_document: block.codeButtons ? label.textDocument : null
        }

        Repeater {
            model: codeBlocks.count

            Item {
                id: code
                required property int index
                readonly property var span: codeBlocks.spans[index] ?? [0, 0]
                // Found again as the text wraps differently.
                readonly property rect first: {
                    label.width;
                    label.contentHeight;
                    return label.positionToRectangle(span[0]);
                }
                readonly property rect last: {
                    label.width;
                    label.contentHeight;
                    return label.positionToRectangle(span[1]);
                }
                y: label.y + first.y
                width: label.width
                height: last.y + last.height - first.y

                HoverHandler {
                    id: codeHover
                }

                ToolButton {
                    id: codeCopyButton
                    anchors.right: parent.right
                    padding: 0
                    implicitWidth: implicitHeight
                    leftInset: -4
                    rightInset: -4
                    topInset: -2
                    bottomInset: -2
                    visible: codeHover.hovered || codeCopied.running
                    focusPolicy: Qt.NoFocus
                    // Codicons' copy, and check once copied.
                    text: codeCopied.running ? "" : ""
                    palette.buttonText: hovered ? Theme.text : Theme.muted
                    onClicked: {
                        Clipboard.copy(codeBlocks.text(code.index), false);
                        codeCopied.restart();
                    }

                    contentItem: Icon {
                        text: codeCopyButton.text
                        color: codeCopyButton.palette.buttonText
                        font: codeCopyButton.font
                    }

                    // Cuts the code's first line, on the code's own color, and is raised while hovered.
                    background: Rectangle {
                        color: codeCopyButton.hovered ? Theme.border : Theme.surface
                        radius: 6
                    }

                    Timer {
                        id: codeCopied
                        interval: 1500
                    }
                }
            }
        }

        // Sits at the right end of the bottom border, in room kept for it, cutting the border like the input's mode.
        Label {
            id: timing
            // The border left showing between the duration and the buttons before it.
            readonly property int gap: 8
            // As wide as the duration gets in its first minute.
            readonly property real least: widest.advanceWidth + leftPadding + rightPadding
            // The room kept for the duration while its command runs or once it shows, at least the least, so the
            // buttons before it stay put as it grows. A longer time widens it, moving them over.
            readonly property real room: block.killable || block.note !== ""
                ? Math.max(least, widestShown, implicitWidth) : 0
            // The widest the duration has been, so its room never narrows back, like when 59m 59s turns to 1h 0m.
            property real widestShown: 0
            onImplicitWidthChanged: widestShown = Math.max(widestShown, implicitWidth)
            // Starts where its room does, so its gap to the buttons never changes; a longer time reaches past the room.
            x: parent.width - room
            anchors.verticalCenter: copyButton.verticalCenter
            leftPadding: 4
            rightPadding: 4
            visible: block.note !== ""
            text: block.note
            color: Theme.muted

            background: BorderCut {
                visible: block.boxed
            }

            TextMetrics {
                id: widest
                font: timing.font
                text: "9.9s"
            }
        }

        // Sits on the bottom border before the duration, shown the whole time the command runs.
        ToolButton {
            id: killButton
            anchors.right: parent.right
            // Clear of the duration's room; its background reaches past it.
            anchors.rightMargin: timing.room + timing.gap - rightInset
            anchors.verticalCenter: copyButton.verticalCenter
            padding: 0
            implicitWidth: implicitHeight
            leftInset: -4
            rightInset: -4
            topInset: -2
            bottomInset: -2
            visible: block.boxed && block.killable
            focusPolicy: Qt.NoFocus
            // Codicons' debug-stop.
            text: ""
            palette.buttonText: hovered ? Theme.red : Theme.muted
            onClicked: block.kill()

            contentItem: Icon {
                text: killButton.text
                color: killButton.palette.buttonText
                font: killButton.font
            }

            // Raised only while hovered, and otherwise cuts the border like the duration.
            background: Item {
                BorderCut {
                    anchors.fill: parent
                }

                Rectangle {
                    anchors.fill: parent
                    visible: killButton.hovered
                    color: Theme.border
                    radius: 6
                }
            }
        }

        ToolButton {
            id: copyButton
            // The duration's room it keeps clear of. Output keeps at least the least room for one, so its button lines up
            // with its command's.
            readonly property real room: block.boxed ? timing.room : Math.max(timing.least, timing.room)
            // It sits before the kill button, or else the duration's room.
            anchors.right: killButton.visible ? killButton.left : parent.right
            // Its background meets the kill button's, both reaching past them, or keeps clear of the duration's room.
            anchors.rightMargin: killButton.visible ? -killButton.leftInset - rightInset
                : room > 0 ? room + timing.gap - rightInset : 0
            // On a box, it sits on the bottom border, level with the duration; on output, over its last line.
            y: block.boxed ? parent.height + block.padding - height / 2 : parent.height - height
            // Only a line high, so it fits a one-line block; its background reaches past it.
            padding: 0
            implicitWidth: implicitHeight
            leftInset: -4
            rightInset: -4
            topInset: -2
            bottomInset: -2
            // Shown while hovering over the block, and while it shows that it copied.
            visible: block.hovered || copied.running
            focusPolicy: Qt.NoFocus
            // Codicons' copy, and check once copied.
            text: copied.running ? "" : ""
            palette.buttonText: hovered ? Theme.text : Theme.muted
            onClicked: {
                Clipboard.copy(block.text, block.textFormat === Text.RichText);
                copied.restart();
            }

            contentItem: Icon {
                text: copyButton.text
                color: copyButton.palette.buttonText
                font: copyButton.font
            }

            // It's raised only while hovered, and otherwise cuts what it sits on: a box's border, like the duration, or
            // output's last line.
            background: Item {
                BorderCut {
                    anchors.fill: parent
                    visible: block.boxed
                }

                Rectangle {
                    anchors.fill: parent
                    visible: copyButton.hovered || !block.boxed
                    color: copyButton.hovered ? Theme.border : Theme.base
                    radius: 6
                }
            }

            Timer {
                id: copied
                interval: 1500
            }
        }

        // Before the copy button, with their backgrounds meeting its.
        Row {
            anchors.right: copyButton.left
            anchors.rightMargin: -copyButton.leftInset + 4
            anchors.verticalCenter: copyButton.verticalCenter
            spacing: 8
            visible: block.actions.length > 0 && (copyButton.visible || block.actions.some(action => action.shown))

            Repeater {
                model: block.actions

                ToolButton {
                    id: actionButton
                    required property var modelData
                    padding: 0
                    implicitWidth: implicitHeight
                    leftInset: -4
                    rightInset: -4
                    topInset: -2
                    bottomInset: -2
                    focusPolicy: Qt.NoFocus
                    // One that's shown shows without hovering, like the harness's buttons that allow a call.
                    visible: copyButton.visible || !!modelData.shown
                    text: modelData.icon
                    palette.buttonText: modelData.style ? Theme[modelData.style] : hovered ? Theme.text : Theme.muted
                    ToolTip.text: modelData.tip
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    onClicked: block.act(modelData.name)

                    contentItem: Icon {
                        text: actionButton.text
                        color: actionButton.palette.buttonText
                        font: actionButton.font
                    }

                    // Raised only while hovered, and on a box, otherwise cuts its border like the copy button.
                    background: Item {
                        BorderCut {
                            anchors.fill: parent
                            visible: block.boxed
                        }

                        Rectangle {
                            anchors.fill: parent
                            visible: actionButton.hovered
                            color: Theme.border
                            radius: 6
                        }
                    }
                }
            }
        }
    }
}
