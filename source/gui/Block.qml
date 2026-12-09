import QtQuick
import QtQuick.Controls

// A block of text, such as a command or what it printed. Hovering over it shows a button that copies it.
Frame {
    id: block
    required property string text
    property int wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    property int textFormat: Text.PlainText
    // Output isn't boxed: it has only a line down its left side, colored by edge.
    property bool boxed: true
    property color edge: Theme.border
    // How long the block's command has taken, as the session words it, shown on its bottom border; while empty, nothing is.
    property string duration: ""
    // Whether the block's command is running and can be killed, which shows a button on its bottom border that signals kill.
    property bool killable: false
    // What the tab's search marks in the text, and where its current match starts, or -1 if it's in another block.
    property string query: ""
    property int currentMatch: -1
    signal kill()
    signal selected()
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
        implicitHeight: label.implicitHeight

        TextEdit {
            id: label
            // The copy button shows over output's last line, so output gets the whole width that the session sized it
            // for.
            width: parent.width
            textFormat: block.textFormat
            wrapMode: block.wrapMode
            readOnly: true
            selectByMouse: true
            activeFocusOnPress: false
            font: block.font
            color: block.palette.windowText
            selectionColor: block.palette.highlight
            selectedTextColor: block.palette.highlightedText
            onSelectedTextChanged: if (selectedText !== "") block.selected()
            Component.onCompleted: show()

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
                query: block.query
                current: block.currentMatch
                color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.3)
                current_color: Theme.accent2
                current_text_color: Theme.base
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
            readonly property real room: block.boxed && (block.killable || block.duration !== "")
                ? Math.max(least, widestShown, implicitWidth) : 0
            // The widest the duration has been, so its room never narrows back, like when 59m 59s turns to 1h 0m.
            property real widestShown: 0
            onImplicitWidthChanged: widestShown = Math.max(widestShown, implicitWidth)
            // Starts where its room does, so its gap to the buttons never changes; a longer time reaches past the room.
            x: parent.width - room
            anchors.verticalCenter: copyButton.verticalCenter
            leftPadding: 4
            rightPadding: 4
            visible: block.boxed && block.duration !== ""
            text: block.duration
            color: Theme.muted
            background: BorderCut {}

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
            // The duration's room it keeps clear of. Output has no duration, but keeps the least room for one, so its
            // button lines up with its command's.
            readonly property real room: block.boxed ? timing.room : timing.least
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
    }
}
