import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: bar
    required property var status
    signal openPage(string kind)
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
        // What clicking it opens: "model" for the model picker, or empty for nothing.
        required property string action
        // By the theme's name for it, so it follows a change of theme, or else as given, like a hex code.
        readonly property color tone: Theme[style] ?? Theme.color(style)
        signal activated()
        spacing: 6

        HoverHandler {
            enabled: segment.action !== ""
            cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
            enabled: segment.action !== ""
            onTapped: segment.activated()
        }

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

    function activate(segment) {
        if (segment.action === "model")
            picker.openAbove(segment);
    }

    ModelPicker {
        id: picker
        onOpenPage: kind => bar.openPage(kind)
    }

    RowLayout {
        anchors.fill: parent
        spacing: 16

        Repeater {
            model: bar.status.left

            Segment {
                id: leftSegment
                onActivated: bar.activate(leftSegment)
            }
        }

        Item {
            Layout.fillWidth: true
        }

        Repeater {
            model: bar.status.right

            Segment {
                id: rightSegment
                onActivated: bar.activate(rightSegment)
            }
        }
    }
}
