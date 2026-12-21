import QtQuick
import QtQuick.Layouts
import gui
import chat

Item {
    id: start
    signal newTab(url target)
    onVisibleChanged: if (visible) newChat.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) newChat.forceActiveFocus() })

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        spacing: 16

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
            visible: SavedChats.rows.some(row => row.target)
            color: Theme.surface
            radius: 12

            ColumnLayout {
                id: savedColumn
                anchors.fill: parent
                anchors.margins: 4
                spacing: 4

                OneLineTextField {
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
                        SavedChats.rows;
                        return SavedChats.find_dialogues(search.text);
                    }
                    onPicked: row => row.action === "delete_all" ? SavedChats.delete_all() : start.newTab(row.target)
                    onButtonClicked: (row, name) => SavedChats.click_row_button(name, row.target)
                }
            }
        }
    }
}
