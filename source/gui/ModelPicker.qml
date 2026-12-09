import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Picks the AI model, from those of every provider that's set up, and how much effort it puts in. It opens above the item
// it's given, lined up with its right end.
Popup {
    id: picker
    readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
    readonly property real rowHeight: Math.ceil(metrics.height) + 8
    signal openPage(string kind)
    width: 320
    padding: 4
    // Kept inside the window.
    margins: 8
    x: parent ? parent.width - width : 0
    y: -height - 6
    onAboutToShow: AI.refresh()

    function openAbove(item) {
        parent = item;
        open();
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    FontMetrics {
        id: metrics
        font: picker.font
    }

    contentItem: ColumnLayout {
        spacing: 0

        ListView {
            id: list
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, 12 * picker.rowHeight)
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: AI.choices
            ScrollBar.vertical: ScrollBar {}

            // Each is a provider's heading, one of its models, or a note in place of them, like while they load.
            delegate: Label {
                id: row
                required property var modelData
                readonly property bool isModel: modelData.kind === "model"
                readonly property bool chosen: isModel && modelData.provider === AI.provider && modelData.model === AI.model
                width: ListView.view.width
                height: isModel ? picker.rowHeight : implicitHeight
                leftPadding: isModel ? 28 : 8
                rightPadding: 8
                topPadding: 4
                bottomPadding: 4
                verticalAlignment: Text.AlignVCenter
                text: modelData.text
                textFormat: Text.PlainText
                elide: isModel ? Text.ElideRight : Text.ElideNone
                wrapMode: isModel ? Text.NoWrap : Text.Wrap
                font.bold: modelData.kind === "heading"
                color: chosen ? Theme.text : isModel ? Theme.muted : modelData.kind === "heading" ? Theme.muted : Theme.red

                background: Rectangle {
                    radius: 8
                    color: row.isModel && (hover.hovered || row.chosen) ? picker.raisedColor : "transparent"
                }

                // Codicons' check.
                Label {
                    x: 8
                    anchors.verticalCenter: parent.verticalCenter
                    visible: row.chosen
                    text: ""
                    color: Theme.accent2
                }

                HoverHandler {
                    id: hover
                    enabled: row.isModel
                    cursorShape: Qt.PointingHandCursor
                }

                TapHandler {
                    enabled: row.isModel
                    onTapped: AI.choose(row.modelData.provider, row.modelData.model)
                }
            }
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
}
