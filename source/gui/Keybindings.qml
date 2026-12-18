import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsView {
    title: "Keybindings"

    Repeater {
        model: Keymap.sections

        SettingsSection {
            id: section
            required property var modelData
            title: modelData.title

            Repeater {
                model: section.modelData.actions

                RowLayout {
                    id: row
                    required property var modelData
                    Layout.fillWidth: true

                    Label {
                        Layout.fillWidth: true
                        text: row.modelData.label
                    }

                    Button {
                        id: keys
                        property bool recording: false
                        Layout.preferredWidth: 180
                        text: recording ? "Press keys…" : row.modelData.keys || "None"
                        palette.buttonText: recording ? Theme.accent : row.modelData.keys ? Theme.text : Theme.muted
                        onClicked: {
                            recording = true;
                            forceActiveFocus();
                        }
                        onActiveFocusChanged: if (!activeFocus) recording = false

                        // Ignore shortcuts while recording.
                        Keys.onShortcutOverride: event => event.accepted = recording
                        Keys.onPressed: event => {
                            if (!recording)
                                return;
                            event.accepted = true;
                            if (event.key === Qt.Key_Escape) {
                                recording = false;
                            } else if (event.key === Qt.Key_Backspace && event.modifiers === Qt.NoModifier) {
                                recording = false;
                                Keymap.bind(row.modelData.action, "");
                            } else {
                                const name = Keymap.describe_key(event.key, event.modifiers);
                                if (name !== "") { // Wait on modifiers like Ctrl.
                                    recording = false;
                                    Keymap.bind(row.modelData.action, name);
                                }
                            }
                        }
                    }

                    Button {
                        text: "Reset"
                        enabled: row.modelData.keys !== row.modelData.default
                        onClicked: Keymap.bind(row.modelData.action, row.modelData.default)
                    }
                }
            }
        }
    }
}
