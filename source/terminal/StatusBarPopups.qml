import QtQuick
import gui

// The terminal's popups for its status bar.
Item {
    required property var bar

    function open(action, segment) {
        if (action.startsWith("program:")) {
            program.rows = bar.status.describe_program(action.slice("program:".length));
            program.openAbove(segment);
            return;
        }
        ({ files: explorer, git: changes })[action]?.openAbove(segment);
    }

    // The file explorer: a tree from the shell's folder. A folder's triangle opens or closes it, clicking a folder runs
    // cd into it, clicking a file puts its path in the input, and .. moves the tree's top up a folder.
    RowListPopup {
        id: explorer
        // Listed only while open, so it's fresh each time, and a big folder isn't listed for nothing.
        rows: explorer.visible ? bar.status.entries : []
        tree: true
        fillAbove: bar
        onPicked: row => {
            if (row.up) {
                bar.status.go_up();
                return;
            }
            explorer.close();
            if (!row.folder)
                bar.insertText(row.insert);
            else if (!row.current)
                bar.runCommand("cd " + row.insert);
        }
        onToggled: row => bar.status.toggle_folder(row.path)
    }

    // Where a toolchain's program is, like the python that gave its version. Picking a path puts it in the input.
    RowListPopup {
        id: program
        width: 440
        onPicked: row => {
            program.close();
            bar.insertText(row.insert);
        }
    }

    // The repository's changed files, grouped as git status groups them. Picking a file puts its path in the input.
    RowListPopup {
        id: changes
        rows: changes.visible ? bar.status.changes : []
        onPicked: row => {
            changes.close();
            bar.insertText(row.insert);
        }
    }
}
