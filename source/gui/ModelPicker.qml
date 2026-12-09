import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Picks the AI model, from those of every provider that's set up, and how much effort it puts in, for a choice: a tab's
// own, or an app's default.
StatusPopup {
    id: picker
    property var choice: AI.main
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    signal openPage(string kind)
    onAboutToShow: AI.refresh()

    // A heading for each provider that's set up, then its models, or a note while it has none.
    PopupList {
        id: list
        rows: {
            const row = (kind, text, extra) => Object.assign(
                { kind: kind, text: text, icon: "", style: "", chosen: false, current: false }, extra);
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
                        const chosen = provider.id === picker.choice.provider && model.id === picker.choice.model;
                        rows.push(row("item", model.name, { chosen: chosen, provider: provider.id, model: model.id }));
                    }
                }
            }
            return rows;
        }
        onPicked: row => picker.choice.choose(row.provider, row.model)
    }

    Label {
        Layout.fillWidth: true
        visible: list.count === 0
        padding: 8
        text: "No provider is set up yet. Set one up under AI."
        wrapMode: Text.Wrap
        color: Theme.accent

        HoverHandler {
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            onTapped: {
                picker.close();
                picker.openPage("ai");
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.topMargin: 4
        Layout.bottomMargin: 4
        visible: picker.choice.efforts.length > 0
        implicitHeight: 1
        color: Theme.border
    }

    Label {
        visible: picker.choice.efforts.length > 0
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
        visible: picker.choice.efforts.length > 0
        spacing: 4

        Repeater {
            model: picker.choice.efforts

            Label {
                id: effort
                required property string modelData
                readonly property bool chosen: picker.choice.effort === modelData
                leftPadding: 10
                rightPadding: 10
                topPadding: 4
                bottomPadding: 4
                text: modelData
                color: chosen ? Theme.text : Theme.muted

                background: Rectangle {
                    radius: 8
                    color: effort.chosen || effortHover.hovered ? picker.raisedColor : "transparent"
                    border.color: effort.chosen ? Theme.accent2 : "transparent"
                }

                HoverHandler {
                    id: effortHover
                    cursorShape: Qt.PointingHandCursor
                }

                TapHandler {
                    onTapped: picker.choice.set_effort(effort.modelData)
                }
            }
        }
    }
}
