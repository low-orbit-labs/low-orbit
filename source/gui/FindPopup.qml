import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: findPopup
    property Item tab: null
    readonly property var search: tab ? tab.matches : null
    readonly property int count: search ? search.count : 0
    readonly property bool focused: field.activeFocus
    x: parent ? parent.width - width : 0
    y: parent ? parent.height : 0
    padding: 4
    closePolicy: Popup.NoAutoClose
    visible: !!tab && tab.finding
    onTabChanged: field.text = tab ? tab.findText : ""

    function takeFocus() {
        field.selectAll();
        field.forceActiveFocus();
    }

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 12
    }

    component IconButton: ToolButton {
        id: iconButton
        implicitWidth: implicitHeight
        focusPolicy: Qt.NoFocus
        palette.buttonText: !enabled ? Theme.border : hovered ? Theme.text : Theme.muted

        background: Rectangle {
            color: iconButton.hovered ? Theme.border : "transparent"
            radius: 8
        }
    }

    RowLayout {
        spacing: 2

        OneLineTextField {
            id: field
            Layout.preferredWidth: 220
            onTextChanged: if (findPopup.tab) findPopup.tab.findText = text

            Keys.onPressed: event => {
                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                    findPopup.search.step(event.modifiers & Qt.ShiftModifier ? 1 : -1);
                    event.accepted = true;
                } else if (event.key === Qt.Key_Escape) {
                    findPopup.tab.finding = false;
                    event.accepted = true;
                }
            }
        }

        // At least as wide as "No results"
        Label {
            id: countLabel
            Layout.leftMargin: 6
            Layout.rightMargin: 4
            Layout.minimumWidth: noResults.advanceWidth
            horizontalAlignment: Text.AlignHCenter
            text: field.text === "" ? "" : findPopup.count === 0 ? noResults.text : `${findPopup.search.index + 1} of ${findPopup.count}`
            color: findPopup.count === 0 ? Theme.red : Theme.muted

            TextMetrics {
                id: noResults
                font: countLabel.font
                text: "No results"
            }
        }

        // Up arrow
        IconButton {
            text: ""
            enabled: findPopup.count > 0
            onClicked: findPopup.search.step(-1)
        }

        // Down arrow
        IconButton {
            text: ""
            enabled: findPopup.count > 0
            onClicked: findPopup.search.step(1)
        }

        // Close
        IconButton {
            text: ""
            onClicked: findPopup.tab.finding = false
        }
    }
}
