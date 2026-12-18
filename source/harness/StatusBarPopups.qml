import QtQuick
import gui

// The harness's popups for its status bar.
Item {
    required property var bar

    function open(action, segment, query) {
        const popup = ({ sessions: sessionList, sandbox: sandbox, commands: commands, subagents: subagents, folders: folders, attachments: attachmentList, git: changes })[action];
        if (!popup)
            return;
        if (action === "commands")
            bar.status.name_commands();
        popup.openAbove(segment);
        if (action === "sessions" && query)
            sessionList.query = query;
    }

    // The sessions saved in the tab's folder, with the tab's own in bold. Picking one opens it in a new tab, or goes
    // to its tab if it's open. Typing finds sessions by what's in them, and Enter opens the first found.
    RowListPopup {
        id: sessionList
        searchable: true
        fillAbove: bar
        rows: {
            if (!sessionList.visible)
                return [];
            // Read so the rows update when the sessions change, like when one is deleted.
            bar.status.sessions;
            return bar.status.find_sessions(sessionList.query);
        }
        onPicked: row => {
            if (row.action === "delete_all") {
                bar.status.delete_all_sessions();
                return;
            }
            sessionList.close();
            bar.openTab(row.target);
        }
        onActed: (row, name) => bar.status.act(name, row.target)
    }

    // The added folders, each with a button that removes it.
    RowListPopup {
        id: folders
        width: Math.min(480, bar.width - 16)
        rows: folders.visible ? bar.status.folders : []
        onActed: (row, name) => bar.status.act(name, row.target)
    }

    // The files the user gave with messages, each with a button that deletes it from them.
    RowListPopup {
        id: attachmentList
        width: Math.min(480, bar.width - 16)
        rows: attachmentList.visible ? bar.status.attachments : []
        onActed: (row, name) => bar.status.act(name, row.target)
    }

    // Why commands aren't sandboxed.
    RowListPopup {
        id: sandbox
        width: Math.min(480, bar.width - 16)
        rows: sandbox.visible ? bar.status.sandbox : []
    }

    // The working subagents, each with how long it has worked, the tokens it used and a button that stops it. Picking
    // one opens its transcript.
    RowListPopup {
        id: subagents
        width: Math.min(480, bar.width - 16)
        rows: subagents.visible ? bar.status.subagents : []
        onPicked: row => {
            subagents.close();
            bar.openTab(row.target);
        }
        onActed: (row, name) => bar.status.act(name, row.target)
    }

    // The running commands, under the names the assistant gives them, each with how long it has run and a button that
    // kills it.
    RowListPopup {
        id: commands
        width: Math.min(480, bar.width - 16)
        rows: commands.visible ? bar.status.commands : []
        onActed: (row, name) => bar.status.act(name, row.target)
    }

    // The files the session changed, grouped as git status groups them, like the terminal's. Picking one puts it in
    // the input as an @ include. Above them, Review and stage does what /git does.
    RowListPopup {
        id: changes
        rows: changes.visible ? bar.status.changes : []
        onPicked: row => {
            changes.close();
            if (row.review)
                bar.status.review_changes();
            else
                bar.insertText(row.insert);
        }
    }
}
