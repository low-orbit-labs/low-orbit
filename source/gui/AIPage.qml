import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PageView {
    title: "AI Provider"

    Section {
        Repeater {
            model: AI.catalog

            ColumnLayout {
                id: row
                required property var modelData
                readonly property string provider: modelData.id
                readonly property bool saved: AI.saved[provider] ?? false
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
                        placeholderText: "http://localhost:11434/v1"
                        onEditingFinished: AI.set_url(text)
                    }

                    TextField {
                        Layout.fillWidth: true
                        echoMode: TextInput.Password
                        placeholderText: row.saved ? "Key saved" : row.provider === "custom" ? "API key (optional)" : "API key"
                        onEditingFinished: {
                            if (text !== "") {
                                AI.set_key(row.provider, text);
                                clear();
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
