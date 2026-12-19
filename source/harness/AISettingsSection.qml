import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import harness

// The harness's AI block on the Settings page.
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

    Label {
        Layout.fillWidth: true
        visible: Harness.problem !== ""
        text: Harness.problem
        color: Theme.red
        wrapMode: Text.Wrap
    }
}
