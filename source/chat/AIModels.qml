import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui
import chat

// The chat's row below the AI page's default models, which picks what reads replies aloud for /read and /voice. Its
// popup also lists the voices of the one picked. Kokoro and the system's voice speak on this computer. The rest are
// providers set up below.
ColumnLayout {
    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Read aloud"
        }

        Button {
            id: pick
            Layout.preferredWidth: 260
            text: OutputSpeech.summary
            onClicked: picker.openAbove(pick)
        }
    }

    StatusPopup {
        id: picker
        readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))

        rows: OutputSpeech.models.map(model => ({
            kind: "item", text: model.name, icon: "", style: "", chosen: model.id === OutputSpeech.model, current: false,
            model: model.id
        }))
        onPicked: row => OutputSpeech.choose_model(row.model)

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
                    readonly property bool chosen: OutputSpeech.voice === modelData.id
                    leftPadding: 10
                    rightPadding: 10
                    topPadding: 4
                    bottomPadding: 4
                    text: modelData.name
                    color: chosen ? Theme.text : Theme.muted
                    ToolTip.text: modelData.tip
                    ToolTip.visible: voiceHover.hovered && modelData.tip !== modelData.name
                    ToolTip.delay: 500

                    background: Rectangle {
                        radius: 8
                        color: voice.chosen || voiceHover.hovered ? picker.raisedColor : "transparent"
                        border.color: voice.chosen ? Theme.accent2 : "transparent"
                    }

                    HoverHandler {
                        id: voiceHover
                        cursorShape: Qt.PointingHandCursor
                    }

                    TapHandler {
                        onTapped: OutputSpeech.choose_voice(voice.modelData.id)
                    }
                }
            }
        }
    }
}
