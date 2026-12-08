import QtQuick
import QtQuick.Controls

TextArea {
    id: input
    property string mode
    readonly property color modeColor: mode === "" ? Theme.accent : mode === "Staged" ? Theme.accent3 : Theme.accent2
    signal submitted(string text)
    signal switchMode()
    signal escaped()
    placeholderText: "Your command"
    padding: 12

    background: Rectangle {
        color: Theme.base
        // Dimmed, so it shows the mode without drawing the eye.
        border.color: Qt.rgba(input.modeColor.r, input.modeColor.g, input.modeColor.b, 0.5)
        radius: 12
    }

    // Sits on the bottom border, cutting it like a legend, with its text aligned to the input's.
    Label {
        id: modeLabel
        x: input.leftPadding - leftPadding
        y: input.height - height / 2
        leftPadding: 4
        rightPadding: 4
        visible: input.mode !== ""
        text: input.mode
        color: input.modeColor
        font.bold: true
        background: Rectangle {
            color: Theme.base
        }
    }

    function fill(text) {
        input.text = text;
        input.cursorPosition = text.length;
    }

    Keys.onPressed: event => {
        const enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter;
        const shiftTab = event.key === Qt.Key_Backtab || (event.key === Qt.Key_Tab && event.modifiers & Qt.ShiftModifier);
        if (enter && !(event.modifiers & Qt.ShiftModifier)) {
            const text = input.text;
            input.clear();
            input.submitted(text);
            event.accepted = true;
        } else if (shiftTab) {
            input.switchMode();
            event.accepted = true;
        } else if (event.key === Qt.Key_Escape) {
            input.escaped();
            event.accepted = true;
        }
    }
}
