import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: statusBar
    required property var status
    // The tab's own model, which the model picker changes, and the tab's own assistant model in an app that has one,
    // like the chat. Without one, the picker changes the app's default assistant.
    property var pickedBackend: null
    property var pickedAssistantBackend: null
    // The app's own popups, which its segments open with open(action, segment, query). They get the bar as statusBar.
    property url popups
    signal openPage(string kind)
    signal runCommand(string command)
    signal insertText(string text)
    signal openTab(url target)
    // A segment that runs a meta-command was clicked, like the chat's read-aloud segment, which runs /voice to stop.
    signal pressCommand(string name)
    // One of the bar's popups closed, so the tab can give its input the keys back.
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
        // What clicking it opens: "model" for the model picker, "assistant" for the assistant's, any other name for one
        // of the app's popups, like the terminal's "files", or empty for nothing. An action that starts with a slash
        // runs that meta-command instead, like the chat's "/voice".
        required property string action
        // style is the theme's name for a color, so it follows a change of theme, or a color itself, like a hex code.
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

    // Acts as if the segment with this action were clicked. The chat's /resume opens the saved chats this way,
    // searched for the query if there is one.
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
