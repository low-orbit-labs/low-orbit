import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Picks a backend's AI model, from every provider that's set up, and how much effort the model puts in. The picked
// backend is a tab's own or an app's default.
RowListPopup {
    id: modelPicker
    property var pickedBackend: AI.main
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    signal openPage(string kind)
    onAboutToShow: AI.refresh()

    // A heading for each provider that's set up, then its models, or a note while it has none.
    rows: {
        const row = (kind, text, extra) => Object.assign(
            { kind: kind, text: text, icon: "", style: "", picked: false, current: false }, extra);
        const rows = [];
        for (const provider of AI.listing) {
            rows.push(row("heading", provider.name));
            if (provider.problem) {
                rows.push(row("note", provider.problem, { style: "red" }));
            } else if (provider.loading) {
                rows.push(row("note", "Loading models…", { style: "muted" }));
            } else if (provider.models.length === 0) {
                rows.push(row("note", "It has no models.", { style: "muted" }));
            } else {
                for (const model of provider.models) {
                    const picked = provider.id === modelPicker.pickedBackend.provider
                        && model.id === modelPicker.pickedBackend.model;
                    rows.push(row("item", model.name, { picked: picked, provider: provider.id, model: model.id }));
                }
            }
        }
        return rows;
    }
    onPicked: row => modelPicker.pickedBackend.pick(row.provider, row.model)

    Label {
        Layout.fillWidth: true
        visible: modelPicker.rows.length === 0
        padding: 8
        text: "No provider is set up yet. Set one up in Settings."
        wrapMode: Text.Wrap
        color: Theme.accent

        HoverHandler {
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            onTapped: {
                modelPicker.close();
                modelPicker.openPage("settings");
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.topMargin: 4
        Layout.bottomMargin: 4
        visible: modelPicker.pickedBackend.efforts.length > 0
        implicitHeight: 1
        color: Theme.border
    }

    Label {
        visible: modelPicker.pickedBackend.efforts.length > 0
        padding: 4
        leftPadding: 8
        text: "Effort"
        font.bold: true
        color: Theme.muted
    }

    Flow {
        Layout.fillWidth: true
        Layout.leftMargin: 4
        Layout.bottomMargin: 4
        visible: modelPicker.pickedBackend.efforts.length > 0
        spacing: 4

        Repeater {
            model: modelPicker.pickedBackend.efforts

            Label {
                id: effort
                required property string modelData
                readonly property bool picked: modelPicker.pickedBackend.effort === modelData
                leftPadding: 10
                rightPadding: 10
                topPadding: 4
                bottomPadding: 4
                text: modelData
                color: effort.picked ? Theme.text : Theme.muted

                background: Rectangle {
                    radius: 8
                    color: effort.picked || effortHover.hovered ? modelPicker.raisedColor : "transparent"
                    border.color: effort.picked ? Theme.accent2 : "transparent"
                }

                HoverHandler {
                    id: effortHover
                    cursorShape: Qt.PointingHandCursor
                }

                TapHandler {
                    onTapped: modelPicker.pickedBackend.set_effort(effort.modelData)
                }
            }
        }
    }
}
