import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Picks the AI model, from those of every provider that's set up, and how much effort it puts in.
StatusPopup {
    id: picker
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    signal openPage(string kind)
    onAboutToShow: AI.refresh()

    PopupList {
        id: list
        rows: AI.choices
        onPicked: row => AI.choose(row.provider, row.model)
    }

    Label {
        Layout.fillWidth: true
        visible: list.count === 0
        padding: 8
        text: "No provider is set up yet. Set one up under AI Provider."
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
        visible: AI.efforts.length > 0
        implicitHeight: 1
        color: Theme.border
    }

    Label {
        visible: AI.efforts.length > 0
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
        visible: AI.efforts.length > 0
        spacing: 4

        Repeater {
            model: AI.efforts

            Label {
                id: effort
                required property string modelData
                readonly property bool chosen: AI.effort === modelData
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
                    onTapped: AI.set_effort(effort.modelData)
                }
            }
        }
    }
}
