import QtQuick
import gui

Item {
    required property var statusBar

    function open(action, segment) {
        if (action.startsWith("program:")) {
            program.rows = statusBar.status.toolchains.describe_program(action.slice("program:".length));
            program.openAbove(segment);
            return;
        }
        ({ files: explorer, git: changes })[action]?.openAbove(segment);
    }

    RowListPopup {
        id: explorer
        rows: explorer.visible ? statusBar.status.tree.entries : []
        tree: true
        fillAbove: statusBar
        onPicked: row => {
            if (row.up) {
                statusBar.status.tree.go_up();
                return;
            }
            explorer.close();
            if (!row.folder)
                statusBar.insertText(row.insert);
            else if (!row.current)
                statusBar.runCommand("cd " + row.insert);
        }
        onToggled: row => statusBar.status.tree.toggle_folder(row.path)
    }

    RowListPopup {
        id: program
        width: 440
        onPicked: row => {
            program.close();
            statusBar.insertText(row.insert);
        }
    }

    RowListPopup {
        id: changes
        rows: changes.visible ? statusBar.status.git_status.changes : []
        onPicked: row => {
            changes.close();
            statusBar.insertText(row.insert);
        }
    }
}
