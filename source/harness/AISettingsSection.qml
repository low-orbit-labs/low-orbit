import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import harness

// The harness's rows in the Settings page's AI block.
ColumnLayout {
    spacing: 12

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Check commands in Auto mode with"
        }

        ComboBox {
            model: [{ id: "assistant", name: "Assistant" }, { id: "main", name: "Main" }]
            textRole: "name"
            valueRole: "id"
            currentIndex: model.findIndex(option => option.id === Harness.checker)
            onActivated: Harness.set_checker(currentValue)
        }
    }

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

    Label {
        Layout.fillWidth: true
        visible: Harness.problem !== ""
        text: Harness.problem
        color: Theme.red
        wrapMode: Text.Wrap
    }
}
