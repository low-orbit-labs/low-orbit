import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The settings in blocks: the app's General, AI, AI Providers, Appearance, Sound, then the app's own, like the
// terminal's Apps. The settings file has a table for each, like [general], in the same order, which BLOCKS in
// settings.py keeps.
PageView {
    id: page
    // The app's General block, like the chat's for deleting old chats, its rows in the AI block, like the chat's voice
    // for reading aloud, and its own blocks at the end, like the terminal's apps for /editor and /harness.
    property url generalSection
    property url aiSection
    property url section
    title: "Settings"

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: page.generalSection
    }

    PageSection {
        title: "AI"

        Repeater {
            model: [{ name: AI.assistant ? "Main" : "Model", pickedBackend: AI.main }].concat(AI.assistant ? [{ name: "Assistant", pickedBackend: AI.assistant }] : [])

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
                    text: defaultRow.modelData.pickedBackend.summary || "None"
                    onClicked: {
                        picker.pickedBackend = defaultRow.modelData.pickedBackend;
                        picker.openAbove(pick);
                    }
                }
            }
        }

        ModelPicker {
            id: picker
        }

        // What hears voice input: Whisper, or a provider set up below.
        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Voice input"
            }

            Button {
                id: speechPick
                Layout.preferredWidth: 260
                text: InputSpeech.summary
                onClicked: speechPicker.openAbove(speechPick)
            }
        }

        SpeechPicker {
            id: speechPicker
        }

        Loader {
            Layout.fillWidth: true
            visible: item !== null
            source: page.aiSection
        }
    }

    PageSection {
        title: "AI Providers"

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
                    text: Markdown.render(row.problem)
                    textFormat: Text.RichText
                    wrapMode: Text.Wrap
                    color: Theme.red
                }
            }
        }
    }

    PageSection {
        title: "Appearance"

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Theme"
            }

            ComboBox {
                Layout.preferredWidth: 260
                model: Theme.names
                currentIndex: Theme.names.indexOf(Theme.name)
                onActivated: index => Theme.pick(Theme.names[index])
            }
        }

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Font"
            }

            ComboBox {
                Layout.preferredWidth: 260
                model: Fonts.families
                currentIndex: Fonts.families.indexOf(Fonts.font.family)
                onActivated: index => Fonts.set_family(Fonts.families[index])
            }
        }

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Prose font"
            }

            ComboBox {
                Layout.preferredWidth: 260
                model: Fonts.prose_families
                currentIndex: Fonts.prose_families.indexOf(Fonts.prose.family)
                onActivated: index => Fonts.set_prose_family(Fonts.prose_families[index])
            }
        }

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Font size"
            }

            SpinBox {
                from: 6
                to: 32
                value: Fonts.font.pointSize
                editable: true
                onValueModified: Fonts.set_size(value)
            }
        }
    }

    PageSection {
        title: "Sound"

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Sound effects"
            }

            SettingsSwitch {
                checked: Sounds.enabled
                onToggled: Sounds.set_enabled(checked)
            }
        }

        RowLayout {
            Layout.fillWidth: true
            enabled: Sounds.enabled

            Label {
                Layout.fillWidth: true
                text: "Volume"
            }

            // The volume is saved when the slider is let go of or moved by keys, and a sound plays at that volume.
            Slider {
                id: volume
                Layout.preferredWidth: 260
                from: 0
                to: 100
                stepSize: 1
                value: Sounds.volume

                function saveVolume() {
                    Sounds.set_volume(Math.round(volume.value));
                    Sounds.play("done");
                }

                onMoved: if (!pressed) saveVolume()
                onPressedChanged: if (!pressed) saveVolume()
            }
        }
    }

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: page.section
    }
}
