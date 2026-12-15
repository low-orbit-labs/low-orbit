import QtQuick
import gui
import chat

// The chat's popup for its status bar.
Item {
    required property var bar

    // Opens the list of chats, searched for the query if there is one, like from /resume.
    function open(action, segment, query) {
        if (action !== "chats")
            return;
        chatList.openAbove(segment);
        if (query)
            chatList.query = query;
    }

    // The saved chats, pinned first. Picking one opens it in a new tab, or goes to its tab if it's already open. Typing
    // finds chats by what's in them.
    StatusPopup {
        id: chatList
        searchable: true
        fillAbove: bar
        rows: {
            if (!chatList.visible)
                return [];
            // Read so this binding updates when the chats change, like when one is deleted.
            SavedChats.rows;
            return bar.status.find_chats(chatList.query);
        }
        onPicked: row => {
            if (row.action === "delete_all") {
                SavedChats.delete_all();
                return;
            }
            chatList.close();
            bar.openTab(row.target);
        }
        onActed: (row, name) => SavedChats.act(name, row.target)
    }
}
