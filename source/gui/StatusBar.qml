import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ToolBar {
    id: bar
    required property var status
    // The tab's own model, which the model picker changes, or else the app's default, and its assistant's, for an app
    // with one, like the chat.
    property var choice: null
    property var assistantChoice: null
    // The app's own popups, which its segments open with open(action, segment, query). They're given the bar.
    property url popups
    // The tab's input box, which an app's popup can open above, like the harness's /btw answer.
    property Item input: null
    signal openPage(string kind)
    signal runCommand(string command)
    signal insertText(string text)
    signal openTab(url target)
    // A segment that runs a meta-command was clicked, like the chat's while its replies are read aloud, which runs /voice
    // to stop.
    signal pressCommand(string name)
    // One of its popups closed, like after something in it was picked, for the tab to give its input the keys back.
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
        running: bar.visible
        onTriggered: bar.status.refresh()
    }

    component Segment: RowLayout {
        id: segment
        required property string icon
        required property string text
        required property string style
        // What clicking it opens: "model" for the model picker, "assistant" for the assistant's, another for one of the
        // app's own popups, like the terminal's "files" for its file explorer, or empty for nothing. One with a slash runs
        // that meta-command instead, as its keys would, like the chat's "/voice".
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

    function activate(segment, query) {
        if (segment.action.startsWith("/")) {
            bar.pressCommand(segment.action.slice(1));
            return;
        }
        if (segment.action === "model" || segment.action === "assistant") {
            picker.choice = segment.action === "model" ? bar.choice ?? AI.main : bar.assistantChoice ?? AI.assistant;
            picker.openAbove(segment);
            return;
        }
        appPopups.item?.open(segment.action, segment, query ?? "");
    }

    // As if the segment with this action were clicked, like the chat's /resume, which opens the saved chats, searched for
    // the query, if it's given one.
    function openAction(action, query) {
        for (const segments of [leftSegments, rightSegments]) {
            for (let index = 0; index < segments.count; index++) {
                if (segments.itemAt(index).action === action) {
                    bar.activate(segments.itemAt(index), query);
                    return;
                }
            }
        }
        // One that no segment opens, like the terminal's /ssh, opens above the bar's left end.
        appPopups.item?.open(action, bar, query ?? "");
    }

    ModelPicker {
        id: picker
        onOpenPage: kind => bar.openPage(kind)
        onClosed: bar.popupClosed()
    }

    Loader {
        id: appPopups
        Component.onCompleted: if (bar.popups.toString() !== "") setSource(bar.popups, { bar: bar })
        onLoaded: {
            for (const each of item.data) {
                if (each instanceof Popup)
                    each.closed.connect(bar.popupClosed);
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 16

        Repeater {
            id: leftSegments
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
            id: rightSegments
            model: bar.status.right

            Segment {
                id: rightSegment
                onActivated: bar.activate(rightSegment)
            }
        }
    }
}
