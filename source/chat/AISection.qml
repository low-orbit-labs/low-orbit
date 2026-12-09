import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The chat's own settings on the AI page.
Section {
    title: "Chats"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Search the web"
        }

        Toggle {
            checked: AI.search
            onToggled: AI.set_search(checked)
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Compact automatically"
        }

        Toggle {
            checked: AI.auto_compact
            onToggled: AI.set_auto_compact(checked)
        }
    }
}
