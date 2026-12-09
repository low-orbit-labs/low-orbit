import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: bar
    required property var status
    position: ToolBar.Footer
    leftPadding: 8
    rightPadding: 8
    palette.windowText: Theme.muted

    background: Rectangle {
        implicitHeight: 26
        color: Theme.surface
    }

    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: bar.visible
        onTriggered: bar.status.refresh()
    }

    component Segment: RowLayout {
        id: segment
        required property string icon
        required property string text
        required property string style
        readonly property color tone: Theme.color(style)
        spacing: 6

        Label {
            visible: segment.icon !== ""
            text: segment.icon
            color: segment.tone
        }

        Label {
            visible: segment.text !== ""
            text: segment.text
            color: segment.tone
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 16

        Repeater {
            model: bar.status.left

            Segment {}
        }

        Item {
            Layout.fillWidth: true
        }

        Repeater {
            model: bar.status.right

            Segment {}
        }
    }
}
