import QtQuick
import QtQuick.Layouts
import gui
import chat

// Shown once every tab is closed. It offers a new chat, an incognito one, or a saved one, the pinned first, each with
// buttons to pin and delete it. New Chat has the keyboard focus at first, and the arrows reach the rest.
Item {
    id: start
    // An empty target opens a new chat, and "incognito:" an incognito one.
    signal newTab(url target)
    onVisibleChanged: if (visible) newChat.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) newChat.forceActiveFocus() })

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        spacing: 16

        // Codicons' add, and eye-closed for a chat that's never saved. Both buttons are as wide as the wider one.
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

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: savedColumn.implicitHeight + 8
            visible: Chats.rows.length > 0
            color: Theme.surface
            radius: 12

            // Typing finds chats by what's in them, and Enter opens the first found.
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

                RowList {
                    id: saved
                    above: search
                    rows: {
                        // Read so this binding updates when the chats change, like when one is deleted.
                        Chats.rows;
                        return Chats.find(search.text);
                    }
                    onPicked: row => row.action ? Chats.act(row.action, "") : start.newTab(row.target)
                    onActed: (row, name) => Chats.act(name, row.target)
                }
            }
        }
    }
}
