import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PageView {
    id: page
    // The action whose new keys are awaited, or empty.
    property string recording: ""
    title: "Keybindings"

    Repeater {
        model: Keybindings.sections

        PageSection {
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
                        readonly property bool recording: page.recording === row.modelData.action
                        Layout.preferredWidth: 180
                        text: recording ? "Press keys…" : row.modelData.keys || "None"
                        palette.buttonText: recording ? Theme.accent : row.modelData.keys ? Theme.text : Theme.muted
                        onClicked: {
                            page.recording = row.modelData.action;
                            forceActiveFocus();
                        }
                        onActiveFocusChanged: if (!activeFocus && recording) page.recording = ""

                        // While recording, keys come here before any shortcut can take them.
                        Keys.onShortcutOverride: event => event.accepted = recording
                        Keys.onPressed: event => {
                            if (!recording)
                                return;
                            event.accepted = true;
                            if (event.key === Qt.Key_Escape) {
                                page.recording = "";
                            } else if (event.key === Qt.Key_Backspace && event.modifiers === Qt.NoModifier) {
                                page.recording = "";
                                Keybindings.bind(row.modelData.action, "");
                            } else {
                                const name = Keybindings.describe_key(event.key, event.modifiers);
                                // Nothing yet while only modifiers, like Ctrl, are down.
                                if (name !== "") {
                                    page.recording = "";
                                    Keybindings.bind(row.modelData.action, name);
                                }
                            }
                        }
                    }

                    Button {
                        text: "Reset"
                        enabled: row.modelData.keys !== row.modelData.default
                        onClicked: Keybindings.bind(row.modelData.action, row.modelData.default)
                    }
                }
            }
        }
    }
}
