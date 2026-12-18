import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsSection {
    title: "AI Providers"

    Repeater {
        model: AI.catalog

        // A custom server's address has a line of its own, above its key.
        GridLayout {
            id: row
            required property var modelData
            readonly property string provider: modelData.id
            readonly property bool custom: provider === "custom"
            readonly property int keyLine: custom ? 1 : 0
            readonly property string key: AI.keys[provider] ?? ""
            readonly property bool saved: key !== ""
            readonly property string problem: AI.problems[provider] ?? ""
            Layout.fillWidth: true
            columnSpacing: 8
            rowSpacing: 4

            Label {
                Layout.row: 0
                Layout.column: 0
                Layout.preferredWidth: 96
                text: row.modelData.name
            }

            TextField {
                Layout.row: 0
                Layout.column: 1
                Layout.fillWidth: true
                visible: row.custom
                placeholderText: "server address like http://localhost:1234/v1"
                text: AI.url
                onEditingFinished: AI.set_url(text)
            }

            TextField {
                id: keyField
                Layout.row: row.keyLine
                Layout.column: 1
                Layout.fillWidth: true
                placeholderText: row.custom ? "API key (optional)" : "API key"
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
                Layout.row: row.keyLine
                Layout.column: 2
                opacity: row.saved ? 1 : 0
                enabled: row.saved
                text: "×"
                focusPolicy: Qt.NoFocus
                onClicked: AI.set_key(row.provider, "")
            }

            Label {
                Layout.row: row.keyLine + 1
                Layout.column: 1
                Layout.columnSpan: 2
                Layout.fillWidth: true
                visible: row.problem !== ""
                text: Markdown.render(row.problem)
                textFormat: Text.RichText
                wrapMode: Text.Wrap
                color: Theme.red
            }
        }
    }
}
