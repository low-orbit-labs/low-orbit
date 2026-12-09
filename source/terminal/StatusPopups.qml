import QtQuick
import gui

// The terminal's popups for its status bar.
Item {
    required property var bar

    function open(action, segment) {
        if (action.startsWith("program:")) {
            programList.rows = bar.status.program(action.slice("program:".length));
            program.openAbove(segment);
            return;
        }
        ({ files: explorer, git: changes })[action]?.openAbove(segment);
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
}
