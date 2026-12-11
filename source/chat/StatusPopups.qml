import QtQuick
import QtQuick.Layouts
import gui

// The chat's popup for its status bar.
Item {
    required property var bar

    // Searched for the query, if it's given one, like by /resume.
    function open(action, segment, query) {
        if (action !== "chats")
            return;
        chatList.openAbove(segment);
        if (query)
            chatSearch.text = query;
    }

    // The saved chats, pinned first; one picked opens in a new tab, or its own if it's open. Typing finds chats by
    // what's in them.
    StatusPopup {
        id: chatList
        focus: true
        onAboutToShow: chatSearch.text = ""
        onOpened: chatSearch.forceActiveFocus()

        FindField {
            id: chatSearch
            Layout.fillWidth: true
            Layout.bottomMargin: 4
            KeyNavigation.down: chatRows
            onAccepted: {
                const first = chatRows.rows.find(row => row.target);
                if (first) {
                    chatList.close();
                    bar.openTab(first.target);
                }
            }
        }

        PopupList {
            id: chatRows
            above: chatSearch
            maximumHeight: chatList.roomAbove(bar) - y
            rows: {
                if (!chatList.visible)
                    return [];
                // Read so the rows follow the chats changing, like one being deleted.
                bar.status.chats;
                return bar.status.find(chatSearch.text);
            }
            onPicked: row => {
                if (row.action) {
                    bar.status.act(row.action, "");
                    return;
                }
                chatList.close();
                bar.openTab(row.target);
            }
            onActed: (row, name) => bar.status.act(name, row.target)
        }
    }
}
