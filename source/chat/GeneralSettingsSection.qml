import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import chat

// The chat's General block on the Settings page: whether old chats are deleted.
PageSection {
    title: "General"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Delete unpinned chats after 30 days"
        }

        SettingsSwitch {
            checked: AutoDeleteSwitch.enabled
            onToggled: AutoDeleteSwitch.set_enabled(checked)
        }
    }
}
