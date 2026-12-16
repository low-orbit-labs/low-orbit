import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import chat

// The chat's section of the Settings page.
PageSection {
    title: "Chats"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Delete unpinned chats after 30 days"
        }

        SettingsSwitch {
            checked: SavedChats.auto_delete
            onToggled: SavedChats.set_auto_delete(checked)
        }
    }
}
