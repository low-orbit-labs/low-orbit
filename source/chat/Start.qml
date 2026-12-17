import QtQuick
import QtQuick.Layouts
import gui
import chat

// Page when there is not an open chat
Item {
    id: start
    signal newTab(url target)
    onVisibleChanged: if (visible) newChat.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) newChat.forceActiveFocus() })

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        spacing: 16

        // Buttons to open a normal chat or incognito chat
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 16

            StartButton {
                id: newChat
                Layout.preferredWidth: Math.max(implicitWidth, incognito.implicitWidth)
                glyph: ""
                text: "New Chat"
                KeyNavigation.right: incognito
                KeyNavigation.down: search
                onClicked: start.newTab("")
            }

            StartButton {
                id: incognito
                Layout.preferredWidth: Math.max(implicitWidth, newChat.implicitWidth)
                glyph: ""
                text: "Incognito Chat"
                KeyNavigation.left: newChat
                KeyNavigation.down: search
                onClicked: start.newTab("incognito:")
            }
        }

        // Chat history
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: savedColumn.implicitHeight + 8
            visible: SavedChats.rows.some(row => row.target)
            color: Theme.surface
            radius: 12

            // Search chats
            ColumnLayout {
                id: savedColumn
                anchors.fill: parent
                anchors.margins: 4
                spacing: 4

                Field {
                    id: search
                    Layout.fillWidth: true
                    KeyNavigation.up: newChat
                    KeyNavigation.down: saved
                    onAccepted: {
                        const first = saved.rows.find(row => row.target);
                        if (first)
                            start.newTab(first.target);
                    }
                }

                // Chats
                RowList {
                    id: saved
                    above: search
                    rows: {
                        // Read so this binding updates when the chats change, like when one is deleted.
                        SavedChats.rows;
                        return SavedChats.find_dialogues(search.text);
                    }
                    onPicked: row => row.action === "delete_all" ? SavedChats.delete_all() : start.newTab(row.target)
                    onActed: (row, name) => SavedChats.act(name, row.target)
                }
            }
        }
    }
}
