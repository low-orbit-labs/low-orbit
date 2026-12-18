import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import harness

// The harness's General block on the Settings page: whether old sessions are deleted.
SettingsSection {
    title: "General"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Delete sessions after 30 days"
        }

        SettingsSwitch {
            checked: AutoDeleteSwitch.enabled
            onToggled: AutoDeleteSwitch.set_enabled(checked)
        }
    }
}
