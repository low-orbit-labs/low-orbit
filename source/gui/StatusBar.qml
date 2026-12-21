import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: statusBar
    required property var status
    property var pickedBackend: null
    property var pickedAssistantBackend: null
    property url popups
    signal openPage(string kind)
    signal runCommand(string command)
    signal insertText(string text)
    signal openTab(url target)
    signal pressCommand(string name)
    signal popupClosed()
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
        running: statusBar.visible
        onTriggered: statusBar.status.refresh()
    }

    component Segment: RowLayout {
        id: segment
        required property string icon
        required property string text
        required property string style
        required property string action
        readonly property color tone: Theme[style] ?? Theme.get_color(style)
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

    function activate(segment, query) {
        if (segment.action.startsWith("/")) {
            statusBar.pressCommand(segment.action.slice(1));
            return;
        }
        if (segment.action === "model" || segment.action === "assistant") {
            picker.pickedBackend = segment.action === "model" ? statusBar.pickedBackend
                : statusBar.pickedAssistantBackend ?? AI.assistant;
            picker.openAbove(segment);
            return;
        }
        appPopups.item?.open(segment.action, segment, query ?? "");
    }

    function openAction(action, query) {
        for (const segments of [leftSegments, rightSegments]) {
            for (let index = 0; index < segments.count; index++) {
                if (segments.itemAt(index).action === action) {
                    statusBar.activate(segments.itemAt(index), query);
                    return;
                }
            }
        }
    }

    ModelPicker {
        id: picker
        onOpenPage: kind => statusBar.openPage(kind)
        onClosed: statusBar.popupClosed()
    }

    Loader {
        id: appPopups
        Component.onCompleted: if (statusBar.popups.toString() !== "") setSource(statusBar.popups, { statusBar: statusBar })
        onLoaded: {
            for (const each of item.data) {
                if (each instanceof Popup)
                    each.closed.connect(statusBar.popupClosed);
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 16

        Repeater {
            id: leftSegments
            model: statusBar.status.left

            Segment {
                id: leftSegment
                onActivated: statusBar.activate(leftSegment)
            }
        }

        Item {
            Layout.fillWidth: true
        }

        Repeater {
            id: rightSegments
            model: statusBar.status.right

            Segment {
                id: rightSegment
                onActivated: statusBar.activate(rightSegment)
            }
        }
    }
}
