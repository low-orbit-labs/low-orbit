import QtQuick
import gui
import chat

Item {
    required property var statusBar

    function open(action, segment, query) {
        if (action === "attachments") {
            attachmentList.openAbove(segment);
            return;
        }
        if (action !== "chats")
            return;
        chatList.openAbove(segment);
        if (query)
            chatList.query = query;
    }

    RowListPopup {
        id: chatList
        searchable: true
        fillAbove: statusBar
        rows: {
            if (!chatList.visible)
                return [];
            SavedChats.rows;
            return statusBar.status.find_chats(chatList.query);
        }
        onPicked: row => {
            if (row.action === "delete_all") {
                SavedChats.delete_all();
                return;
            }
            chatList.close();
            statusBar.openTab(row.target);
        }
        onActed: (row, name) => SavedChats.act(name, row.target)
    }

    RowListPopup {
        id: attachmentList
        width: Math.min(480, statusBar.width - 16)
        rows: attachmentList.visible ? statusBar.status.attachments : []
        onActed: (row, name) => statusBar.status.delete_attachment(row.target)
    }
}
