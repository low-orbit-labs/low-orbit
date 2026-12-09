import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: bar
    required property var status
    signal openPage(string kind)
    signal runCommand(string command)
    signal insertText(string text)
    position: ToolBar.Footer
    leftPadding: 8
    rightPadding: 8
    palette.windowText: Theme.muted

    background: Rectangle {
        implicitHeight: 26
        color: Theme.surface
    }

    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: bar.visible
        onTriggered: bar.status.refresh()
    }

    component Segment: RowLayout {
        id: segment
        required property string icon
        required property string text
        required property string style
        // What clicking it opens: "model" for the model picker, "files" for the file explorer, "git" for the
        // repository's changes, "program:" and a toolchain's name for where its program is, or empty for nothing.
        required property string action
        // By the theme's name for it, so it follows a change of theme, or else as given, like a hex code.
        readonly property color tone: Theme[style] ?? Theme.color(style)
        signal activated()
        spacing: 6

        HoverHandler {
            enabled: segment.action !== ""
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            enabled: segment.action !== ""
            onTapped: segment.activated()
        }

        Label {
            visible: segment.icon !== ""
            text: segment.icon
            color: segment.tone
        }

        Label {
            visible: segment.text !== ""
            text: segment.text
            color: segment.tone
        }
    }

    function activate(segment) {
        if (segment.action.startsWith("program:")) {
            programList.rows = bar.status.program(segment.action.slice("program:".length));
            program.openAbove(segment);
            return;
        }
        const popups = { model: picker, files: explorer, git: changes };
        popups[segment.action]?.openAbove(segment);
    }

    ModelPicker {
        id: picker
        onOpenPage: kind => bar.openPage(kind)
    }

    // Folders and files, as a tree from the shell's folder: a folder's triangle opens or closes it, clicking another folder
    // goes into it with cd, clicking a file puts its path in the input, and .. starts the tree a folder higher.
    StatusPopup {
        id: explorer

        PopupList {
            // Listed only while open, so it's fresh each time, and a big folder isn't listed for nothing.
            rows: explorer.visible ? bar.status.entries : []
            tree: true
            onPicked: row => {
                if (row.up) {
                    bar.status.up();
                    return;
                }
                explorer.close();
                if (!row.folder)
                    bar.insertText(row.insert);
                else if (!row.current)
                    bar.runCommand("cd " + row.insert);
            }
            onToggled: row => bar.status.toggle(row.path)
        }
    }

    // Where a toolchain's program is, like the python that gave its version; a path is put in the input.
    StatusPopup {
        id: program
        width: 440

        PopupList {
            id: programList
            onPicked: row => {
                program.close();
                bar.insertText(row.insert);
            }
        }
    }

    // The repository's changed files, grouped as git status groups them; a file's path is put in the input.
    StatusPopup {
        id: changes

        PopupList {
            rows: changes.visible ? bar.status.changes : []
            onPicked: row => {
                changes.close();
                bar.insertText(row.insert);
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 16

        Repeater {
            model: bar.status.left

            Segment {
                id: leftSegment
                onActivated: bar.activate(leftSegment)
            }
        }

        Item {
            Layout.fillWidth: true
        }

        Repeater {
            model: bar.status.right

            Segment {
                id: rightSegment
                onActivated: bar.activate(rightSegment)
            }
        }
    }
}
