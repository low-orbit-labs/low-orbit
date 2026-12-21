import QtQuick
import gui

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

    RowListPopup {
        id: sessionList
        searchable: true
        fillAbove: statusBar
        rows: {
            if (!sessionList.visible)
                return [];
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
        onButtonClicked: (row, name) => statusBar.status.click_row_button(name, row.target)
    }

    RowListPopup {
        id: folders
        width: Math.min(480, statusBar.width - 16)
        rows: folders.visible ? statusBar.status.folders : []
        onButtonClicked: (row, name) => statusBar.status.click_row_button(name, row.target)
    }

    RowListPopup {
        id: sandbox
        width: Math.min(480, statusBar.width - 16)
        rows: sandbox.visible ? statusBar.status.sandbox : []
    }

    RowListPopup {
        id: subagents
        width: Math.min(480, statusBar.width - 16)
        rows: subagents.visible ? statusBar.status.subagents : []
        onPicked: row => {
            subagents.close();
            statusBar.openTab(row.target);
        }
        onButtonClicked: (row, name) => statusBar.status.click_row_button(name, row.target)
    }

    RowListPopup {
        id: commands
        width: Math.min(480, statusBar.width - 16)
        rows: commands.visible ? statusBar.status.commands : []
        onButtonClicked: (row, name) => statusBar.status.click_row_button(name, row.target)
    }

    RowListPopup {
        id: attachmentList
        rows: attachmentList.visible ? statusBar.status.attachments : []
        onButtonClicked: (row, name) => statusBar.status.click_row_button(name, row.target)
    }

    RowListPopup {
        id: changes
        rows: changes.visible ? statusBar.status.git_status.changes : []
        onPicked: row => {
            changes.close();
            if (row.review)
                statusBar.status.git_status.review_changes();
            else
                statusBar.insertText(row.insert);
        }
    }
}
