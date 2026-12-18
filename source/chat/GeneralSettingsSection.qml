import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import chat

SettingsSection {
    title: "General"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Delete chats after 30 days"
        }

        SettingsSwitch {
            checked: AutoDeleteSwitch.enabled
            onToggled: AutoDeleteSwitch.set_enabled(checked)
        }
    }
}
