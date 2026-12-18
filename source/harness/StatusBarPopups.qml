import QtQuick
import gui

// The harness's popups for its status bar.
Item {
    required property var statusBar

    function open(action, segment, query) {
        const popup = ({ sessions: sessionList, sandbox: sandbox, commands: commands, subagents: subagents, folders: folders, attachments: attachmentList, git: changes })[action];
        if (!popup)
            return;
        if (action === "commands")
            statusBar.status.name_commands();
        popup.openAbove(segment);
        if (action === "sessions" && query)
            sessionList.query = query;
    }

    // The sessions saved in the tab's folder, with the tab's own in bold. Picking one opens it in a new tab, or goes
    // to its tab if it's open. Typing finds sessions by what's in them, and Enter opens the first found.
    RowListPopup {
        id: sessionList
        searchable: true
        fillAbove: statusBar
        rows: {
            if (!sessionList.visible)
                return [];
            // Read so the rows update when the sessions change, like when one is deleted.
            statusBar.status.sessions;
            return statusBar.status.find_sessions(sessionList.query);
        }
        onPicked: row => {
            if (row.action === "delete_all") {
                statusBar.status.delete_all_sessions();
                return;
            }
            sessionList.close();
            statusBar.openTab(row.target);
        }
        onActed: (row, name) => statusBar.status.act(name, row.target)
    }

    // The added folders, each with a button that removes it.
    RowListPopup {
        id: folders
        width: Math.min(480, statusBar.width - 16)
        rows: folders.visible ? statusBar.status.folders : []
        onActed: (row, name) => statusBar.status.act(name, row.target)
    }

    // The files the user gave with messages, each with a button that deletes it from them.
    RowListPopup {
        id: attachmentList
        width: Math.min(480, statusBar.width - 16)
        rows: attachmentList.visible ? statusBar.status.attachments : []
        onActed: (row, name) => statusBar.status.act(name, row.target)
    }

    // Why commands aren't sandboxed.
    RowListPopup {
        id: sandbox
        width: Math.min(480, statusBar.width - 16)
        rows: sandbox.visible ? statusBar.status.sandbox : []
    }

    // The working subagents, each with how long it has worked, the tokens it used and a button that stops it. Picking
    // one opens its transcript.
    RowListPopup {
        id: subagents
        width: Math.min(480, statusBar.width - 16)
        rows: subagents.visible ? statusBar.status.subagents : []
        onPicked: row => {
            subagents.close();
            statusBar.openTab(row.target);
        }
        onActed: (row, name) => statusBar.status.act(name, row.target)
    }

    // The running commands, under the names the assistant gives them, each with how long it has run and a button that
    // kills it.
    RowListPopup {
        id: commands
        width: Math.min(480, statusBar.width - 16)
        rows: commands.visible ? statusBar.status.commands : []
        onActed: (row, name) => statusBar.status.act(name, row.target)
    }

    // The files the session changed, grouped as git status groups them, like the terminal's. Picking one puts it in
    // the input as an @ include. Above them, Review and stage does what /git does.
    RowListPopup {
        id: changes
        rows: changes.visible ? statusBar.status.changes : []
        onPicked: row => {
            changes.close();
            if (row.review)
                statusBar.status.review_changes();
            else
                statusBar.insertText(row.insert);
        }
    }
}
