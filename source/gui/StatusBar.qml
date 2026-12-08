import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: bar
    property var hook
    property var segments: []
    position: ToolBar.Footer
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
        onTriggered: bar.segments = bar.hook()
    }

    RowLayout {
        anchors.verticalCenter: parent.verticalCenter
        spacing: 16

        Repeater {
            model: bar.segments

            Label {
                required property string modelData
                text: modelData
            }
        }
    }
}
