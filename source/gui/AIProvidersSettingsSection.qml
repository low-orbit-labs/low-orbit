import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsSection {
    title: "AI Providers"

    component APIKeyRow: ColumnLayout {
        id: keyRow
        required property string provider
        property string label
        property string placeholder: "API key"
        readonly property string key: AI.keys[provider] ?? ""
        readonly property string problem: AI.problems[provider] ?? ""
        spacing: 4

        RowLayout {
            spacing: 8

            Label {
                Layout.preferredWidth: 96
                text: keyRow.label
            }

            TextField {
                Layout.fillWidth: true
                placeholderText: keyRow.placeholder
                echoMode: TextInput.Password
                text: keyRow.key
                onEditingFinished: {
                    if (text !== keyRow.key)
                        AI.set_key(keyRow.provider, text);
                }
            }

            // Keeps its place while there's no key to remove so the fields line up.
            ToolButton {
                enabled: keyRow.key !== ""
                opacity: enabled ? 1 : 0
                text: "×"
                focusPolicy: Qt.NoFocus
                onClicked: AI.set_key(keyRow.provider, "")
            }
        }

        Label {
            Layout.fillWidth: true
            Layout.leftMargin: 96 + 8
            visible: keyRow.problem !== ""
            text: Markdown.render(keyRow.problem)
            textFormat: Text.RichText
            wrapMode: Text.Wrap
            color: Theme.red
        }
    }

    Repeater {
        model: AI.catalog.filter(entry => entry.id !== "custom")

        APIKeyRow {
            required property var modelData
            label: modelData.name
            provider: modelData.id
        }
    }

    // Custom server
    ColumnLayout {
        spacing: 4

        RowLayout {
            spacing: 8

            Label {
                Layout.preferredWidth: 96
                text: "Custom"
            }

            // Bound to AI.url itself, the text would be reset on every AI.changed, even while it's typed.
            TextField {
                readonly property string url: AI.url
                Layout.fillWidth: true
                placeholderText: "server address like http://localhost:1234/v1"
                text: url
                onEditingFinished: AI.set_url(text)
            }
        }

        APIKeyRow {
            placeholder: "API key (optional)"
            provider: "custom"
        }
    }
}
