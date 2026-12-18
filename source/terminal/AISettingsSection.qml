import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

SettingsSection {
    title: "AI"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Model"
        }

        Button {
            id: modelPick
            Layout.preferredWidth: 260
            text: AI.main.summary || "None"
            onClicked: modelPicker.openAbove(modelPick)
        }
    }

    ModelPicker {
        id: modelPicker
        pickedBackend: AI.main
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
}
