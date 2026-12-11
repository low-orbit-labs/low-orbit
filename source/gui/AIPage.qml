import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PageView {
    id: page
    // The app's own section, if it has one, like the chat's settings for its chats, and its own rows below the default
    // models, like the chat's voice for reading aloud.
    property url section
    property url models
    title: "AI"

    Section {
        title: "Default models"

        Repeater {
            model: [{ name: AI.assistant ? "Main" : "Model", choice: AI.main }].concat(AI.assistant ? [{ name: "Assistant", choice: AI.assistant }] : [])

            RowLayout {
                id: defaultRow
                required property var modelData
                Layout.fillWidth: true

                Label {
                    Layout.fillWidth: true
                    text: defaultRow.modelData.name
                }

                Button {
                    id: pick
                    Layout.preferredWidth: 260
                    text: defaultRow.modelData.choice.summary || "None"
                    onClicked: {
                        picker.choice = defaultRow.modelData.choice;
                        picker.openAbove(pick);
                    }
                }
            }
        }

        ModelPicker {
            id: picker
        }

        // What hears voice input: one of Whisper's models, downloaded the first time it's used, or a provider set up
        // below.
        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Voice input"
            }

            Button {
                id: speechPick
                Layout.preferredWidth: 260
                text: Speech.summary
                onClicked: speechPicker.openAbove(speechPick)
            }
        }

        SpeechPicker {
            id: speechPicker
        }

        Label {
            Layout.fillWidth: true
            visible: Speech.download !== ""
            text: Speech.download
            color: Theme.muted
        }

        Loader {
            Layout.fillWidth: true
            visible: item !== null
            source: page.models
        }
    }

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: page.section
    }

    Section {
        Repeater {
            model: AI.catalog

            ColumnLayout {
                id: row
                required property var modelData
                readonly property string provider: modelData.id
                readonly property string key: AI.keys[provider] ?? ""
                readonly property bool saved: key !== ""
                readonly property string problem: AI.problems[provider] ?? ""
                Layout.fillWidth: true
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Label {
                        id: name
                        Layout.preferredWidth: 96
                        text: row.modelData.name
                    }

                    TextField {
                        Layout.fillWidth: true
                        visible: row.provider === "custom"
                        text: AI.url
                        onEditingFinished: AI.set_url(text)
                    }

                    TextField {
                        id: keyField
                        Layout.fillWidth: true
                        echoMode: TextInput.Password
                        text: row.key
                        onEditingFinished: {
                            if (text !== row.key)
                                AI.set_key(row.provider, text);
                        }

                        // Typing breaks the binding, so a key saved or removed is put back in by hand.
                        Connections {
                            target: row
                            function onKeyChanged() {
                                keyField.text = row.key;
                            }
                        }
                    }

                    // Keeps its place while there's no key to remove, so the fields line up.
                    ToolButton {
                        opacity: row.saved ? 1 : 0
                        enabled: row.saved
                        text: "×"
                        focusPolicy: Qt.NoFocus
                        onClicked: AI.set_key(row.provider, "")
                    }
                }

                Label {
                    Layout.fillWidth: true
                    Layout.leftMargin: name.width + 8
                    visible: row.problem !== ""
                    text: row.problem
                    wrapMode: Text.Wrap
                    color: Theme.red
                }
            }
        }
    }
}
