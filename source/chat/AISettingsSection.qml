import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import chat

SettingsSection {
    title: "AI"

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

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Custom window size"
        }

        SettingsSwitch {
            checked: AI.custom_context
            onToggled: AI.set_custom_context(checked)
        }
    }

    RowLayout {
        Layout.fillWidth: true
        visible: AI.custom_context

        Label {
            Layout.fillWidth: true
            text: "Window size"
        }

        TextField {
            Layout.preferredWidth: 260
            placeholderText: "128000"
            text: AI.context_tokens ? String(AI.context_tokens) : ""
            validator: RegularExpressionValidator {
                regularExpression: /\d*/
            }
            onEditingFinished: AI.set_context_tokens(text)
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Main"
        }

        Button {
            id: mainPick
            Layout.preferredWidth: 260
            text: AI.main.summary || "None"
            onClicked: mainPicker.openAbove(mainPick)
        }
    }

    ModelPicker {
        id: mainPicker
        pickedBackend: AI.main
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Assistant"
        }

        Button {
            id: assistantPick
            Layout.preferredWidth: 260
            text: AI.assistant.summary || "None"
            onClicked: assistantPicker.openAbove(assistantPick)
        }
    }

    ModelPicker {
        id: assistantPicker
        pickedBackend: AI.assistant
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Voice input"
        }

        Button {
            id: inputSpeechPick
            Layout.preferredWidth: 260
            text: InputSpeech.summary
            onClicked: inputSpeechPicker.openAbove(inputSpeechPick)
        }
    }

    InputSpeechPicker {
        id: inputSpeechPicker
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Read aloud"
        }

        Button {
            id: outputSpeechPick
            Layout.preferredWidth: 260
            text: OutputSpeech.summary
            onClicked: outputSpeechPicker.openAbove(outputSpeechPick)
        }
    }

    RowListPopup {
        id: outputSpeechPicker
        readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))

        rows: OutputSpeech.listing.map(model => ({
            kind: "item", text: model.name, icon: "", style: "", picked: model.id === OutputSpeech.picked, current: false,
            model: model.id
        }))
        onPicked: row => OutputSpeech.pick(row.model)

        Rectangle {
            Layout.fillWidth: true
            Layout.topMargin: 4
            Layout.bottomMargin: 4
            visible: OutputSpeech.voices.length > 0
            implicitHeight: 1
            color: Theme.border
        }

        Label {
            visible: OutputSpeech.voices.length > 0
            padding: 4
            leftPadding: 8
            text: "Voice"
            font.bold: true
            color: Theme.muted
        }

        Flow {
            Layout.fillWidth: true
            Layout.leftMargin: 4
            Layout.bottomMargin: 4
            spacing: 4

            Repeater {
                model: OutputSpeech.voices

                Label {
                    id: voice
                    required property var modelData
                    readonly property bool picked: OutputSpeech.voice === modelData.id
                    leftPadding: 10
                    rightPadding: 10
                    topPadding: 4
                    bottomPadding: 4
                    text: modelData.name
                    color: voice.picked ? Theme.text : Theme.muted
                    ToolTip.text: modelData.tip
                    ToolTip.visible: voiceHover.hovered && modelData.tip !== modelData.name
                    ToolTip.delay: 500

                    background: Rectangle {
                        radius: 8
                        color: voice.picked || voiceHover.hovered ? outputSpeechPicker.raisedColor : "transparent"
                        border.color: voice.picked ? Theme.accent2 : "transparent"
                    }

                    HoverHandler {
                        id: voiceHover
                        cursorShape: Qt.PointingHandCursor
                    }

                    TapHandler {
                        onTapped: OutputSpeech.pick_voice(voice.modelData.id)
                    }
                }
            }
        }
    }
}
