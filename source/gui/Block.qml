import QtQuick
import QtQuick.Controls

// A block of text, such as a command or what it printed. Hovering over it shows a button that copies it.
Frame {
    id: block
    required property string text
    property int wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    property int textFormat: Text.PlainText
    // The text's font. The buttons and the note keep the block's own font.
    property font textFont: font
    // Output isn't boxed: it has only a line down its left side, colored by edge.
    property bool boxed: true
    property color edge: Theme.border
    // A note worded by the session. On a command it's how long the command has taken, shown on the bottom border. On
    // output it's something like the tokens a chat's reply used, shown at the right of the buttons' row.
    property string note: ""
    // Whether the block's command is running. A button on the bottom border then signals stop.
    property bool stoppable: false
    // The tab's search query, and where the current match starts in the text, or -1 if it's in another block.
    property string query: ""
    property int currentMatch: -1
    // The buttons besides copy, each {name, icon, tip, shown, style}. Clicking one signals buttonClicked with its name. A button
    // with shown set shows without hovering.
    property var actions: []
    readonly property bool actionRow: !boxed && actions.length > 0
    // Whether each code block in rich text, like a chat's reply, shows a copy button while hovered.
    property bool codeButtons: false
    // Whether the plain text is colored as Markdown, the way a chat message was in the input.
    property bool markdown: false
    // Attached files, each {name, icon}, shown as chips above the text.
    property var attachments: []
    signal stop()
    signal selected()
    signal buttonClicked(string name)
    // The duration and the copy button hang halfway below a box, which keeps room there so nothing covers them.
    bottomInset: boxed ? Math.ceil(timing.height / 2) : 0
    bottomPadding: padding + bottomInset
    onTextChanged: label.showText()

    function copySelection() {
        if (label.selectedText !== "")
            Clipboard.copy(label.getFormattedText(label.selectionStart, label.selectionEnd), block.textFormat === Text.RichText);
    }

    function deselect() {
        label.deselect();
    }

    // The rectangle of the text at a position, in item's coordinates.
    function getRectAt(position, item) {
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
            // The rectangle the glyph's ink fills, measured from the start of its baseline.
            readonly property rect ink: Glyphs.measure_ink(text, font)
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
            // The copy button shows over output's last line, so output gets the whole width the session sized it for.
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
            // A link to action:name does what the button of that name would, like a harness call's link to its details.
            onLinkActivated: link => link.startsWith("action:") ? block.buttonClicked(link.slice(7)) : Qt.openUrlExternally(link)
            Component.onCompleted: showText()

            // On its own, TextEdit keeps the I-beam over a link.
            HoverHandler {
                cursorShape: label.hoveredLink ? Qt.PointingHandCursor : Qt.IBeamCursor
            }

            // Setting the text clears the selection, as when a running command prints, so it's put back.
            function showText() {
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
                // Reading the label's width and height makes these update when the text rewraps.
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
                        Clipboard.copy(codeBlocks.get_text(code.index), false);
                        codeCopied.restart();
                    }

                    contentItem: Icon {
                        text: codeCopyButton.text
                        color: codeCopyButton.palette.buttonText
                        font: codeCopyButton.font
                    }

                    // Covers the end of the code's first line, in the code's own color, and is raised while hovered.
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

        // The note. On a box it sits at the right end of the bottom border, cutting it like the input's mode.
        Label {
            id: timing
            // The border left showing between the duration and the buttons before it.
            readonly property int gap: 8
            // As wide as the duration gets in its first minute.
            readonly property real least: widest.advanceWidth + leftPadding + rightPadding
            // The room kept for the duration while the command runs or the note shows. It's never narrower than least,
            // so the buttons before it stay put as the time grows. A longer time widens it, moving them over.
            readonly property real room: block.stoppable || block.note !== ""
                ? Math.max(least, widestShown, implicitWidth) : 0
            // The widest the duration has been, so its room never narrows back, like when 59m 59s turns to 1h 0m.
            property real widestShown: 0
            onImplicitWidthChanged: widestShown = Math.max(widestShown, implicitWidth)
            // Starts where its room does, so its gap to the buttons never changes.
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
            id: stopButton
            anchors.right: parent.right
            // Clear of the duration's room, counting the background, which reaches past the button.
            anchors.rightMargin: timing.room + timing.gap - rightInset
            anchors.verticalCenter: copyButton.verticalCenter
            padding: 0
            implicitWidth: implicitHeight
            leftInset: -4
            rightInset: -4
            topInset: -2
            bottomInset: -2
            visible: block.boxed && block.stoppable
            focusPolicy: Qt.NoFocus
            // Codicons' debug-stop.
            text: ""
            palette.buttonText: hovered ? Theme.red : Theme.muted
            onClicked: block.stop()

            contentItem: Icon {
                text: stopButton.text
                color: stopButton.palette.buttonText
                font: stopButton.font
            }

            // Raised only while hovered, and otherwise cuts the border like the duration.
            background: Item {
                BorderCut {
                    anchors.fill: parent
                }

                Rectangle {
                    anchors.fill: parent
                    visible: stopButton.hovered
                    color: Theme.border
                    radius: 6
                }
            }
        }

        ToolButton {
            id: copyButton
            // The duration's room, which the button keeps clear of. On output it's never narrower than least, so the
            // copy button lines up with the command's.
            readonly property real room: block.boxed ? timing.room : Math.max(timing.least, timing.room)
            // It sits before the stop button, or else the duration's room.
            anchors.right: stopButton.visible ? stopButton.left : parent.right
            // Its background meets the stop button's, since both reach past their buttons. Without a stop button, it
            // keeps clear of the duration's room.
            anchors.rightMargin: stopButton.visible ? -stopButton.leftInset - rightInset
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

        // The action buttons, before the copy button, with their backgrounds meeting its.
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
                    // A button with shown set shows without hovering, like the harness's buttons that allow a call.
                    visible: copyButton.visible || !!modelData.shown
                    text: modelData.icon
                    palette.buttonText: modelData.style ? Theme[modelData.style] : hovered ? Theme.text : Theme.muted
                    ToolTip.text: modelData.tip
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    onClicked: block.buttonClicked(modelData.name)

                    contentItem: Icon {
                        text: actionButton.text
                        color: actionButton.palette.buttonText
                        font: actionButton.font
                    }

                    // Raised only while hovered. On a box it otherwise cuts the border, like the copy button.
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
