import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The chat's own settings on the AI page.
PageSection {
    title: "Chats"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Search the web"
        }

        SettingsSwitch {
            checked: AI.search_is_allowed
            onToggled: AI.set_search_is_allowed(checked)
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Compact automatically"
        }

        SettingsSwitch {
            checked: AI.auto_compact
            onToggled: AI.set_auto_compact(checked)
        }
    }
}
