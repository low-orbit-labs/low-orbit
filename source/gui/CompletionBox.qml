import QtQuick
import QtQuick.Controls

// Lists completions above the input box, like its history list, with the picked one raised and descriptions aligned.
Popup {
    id: completionBox
    required property Item input
    // Each {word, description}.
    property var options: []
    readonly property real rowHeight: Math.ceil(metrics.height) + 8
    readonly property real wordWidth: Math.min(width / 2, options.reduce((widest, option) => Math.max(widest, metrics.advanceWidth(option.word)), 0))
    property alias currentIndex: list.currentIndex
    signal picked(int index)
    visible: options.length > 0 && input.activeFocus
    closePolicy: Popup.NoAutoClose
    y: -height - 6
    width: input.width
    contentHeight: Math.min(list.contentHeight, 8 * rowHeight)
    padding: 4

    // Moves the pick up or down, wrapping around the ends.
    function step(by) {
        list.currentIndex = (list.currentIndex + by + list.count) % list.count;
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    // Its rows are in the window's font, the code font, though the input may be in prose's.
    FontMetrics {
        id: metrics
        font: Fonts.font
    }

    ListView {
        id: list
        anchors.fill: parent
        clip: true
        model: completionBox.options
        onModelChanged: currentIndex = 0
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
        ScrollBar.vertical: ScrollBar {}

        delegate: Item {
            id: row
            required property var modelData
            required property int index
            width: ListView.view.width
            height: completionBox.rowHeight

            Rectangle {
                anchors.fill: parent
                radius: 8
                color: row.ListView.isCurrentItem ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : "transparent"
            }

            Row {
                anchors.fill: parent
                // Lines the words up with the input's text.
                leftPadding: completionBox.input.leftPadding - completionBox.leftPadding
                rightPadding: 8
                spacing: 16

                Label {
                    anchors.verticalCenter: parent.verticalCenter
                    width: completionBox.wordWidth
                    text: row.modelData.word
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                }

                Label {
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(0, row.width - x - 8)
                    text: row.modelData.description
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                }
            }

            TapHandler {
                onTapped: completionBox.picked(row.index)
            }
        }
    }
}
