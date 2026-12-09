import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Finds text in a tab's blocks. It drops from its parent, the title bar's buttons, lined up with their right end. Enter
// steps up to the match before, as terminals search back from the newest output, and Shift+Enter steps down.
Popup {
    id: bar
    required property var search
    readonly property alias text: field.text
    readonly property bool focused: field.activeFocus
    // Whether it's open in its tab, which it stays while another tab shows, for when its tab comes back.
    property bool shown: false
    x: parent ? parent.width - width : 0
    y: parent ? parent.height : 0
    padding: 4
    closePolicy: Popup.NoAutoClose

    // Opens it, or with it open, selects its text to type over.
    function show() {
        shown = true;
        field.selectAll();
        field.forceActiveFocus();
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    component BarButton: ToolButton {
        id: barButton
        implicitWidth: implicitHeight
        focusPolicy: Qt.NoFocus
        palette.buttonText: !enabled ? Theme.border : hovered ? Theme.text : Theme.muted

        background: Rectangle {
            color: barButton.hovered ? Theme.border : "transparent"
            radius: 8
        }
    }

    RowLayout {
        spacing: 2

        TextField {
            id: field
            Layout.preferredWidth: 220
            placeholderText: "Find"

            background: Rectangle {
                color: Theme.base
                border.color: field.activeFocus ? Theme.accent : Theme.border
                radius: 8
            }

            Keys.onPressed: event => {
                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                    bar.search.step(event.modifiers & Qt.ShiftModifier ? 1 : -1);
                    event.accepted = true;
                } else if (event.key === Qt.Key_Escape) {
                    bar.shown = false;
                    event.accepted = true;
                }
            }
        }

        // At least as wide as "No results", so the buttons after it stay put as the count changes.
        Label {
            id: count
            Layout.leftMargin: 6
            Layout.rightMargin: 4
            Layout.minimumWidth: noResults.advanceWidth
            horizontalAlignment: Text.AlignHCenter
            text: field.text === "" ? "" : bar.search.count === 0 ? noResults.text : `${bar.search.index + 1} of ${bar.search.count}`
            color: bar.search.count === 0 ? Theme.red : Theme.muted

            TextMetrics {
                id: noResults
                font: count.font
                text: "No results"
            }
        }

        // Codicons' arrow-up, arrow-down and close.
        BarButton {
            text: ""
            enabled: bar.search.count > 0
            onClicked: bar.search.step(-1)
        }

        BarButton {
            text: ""
            enabled: bar.search.count > 0
            onClicked: bar.search.step(1)
        }

        BarButton {
            text: ""
            onClicked: bar.shown = false
        }
    }
}
