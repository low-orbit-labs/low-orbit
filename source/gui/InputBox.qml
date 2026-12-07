import QtQuick
import QtQuick.Controls

TextArea {
    id: input
    property string mode
    signal submitted(string text)
    signal switchMode()
    signal escaped()
    placeholderText: "Your command"
    leftPadding: padding + (modeLabel.visible ? modeLabel.width + 6 : 0)

    Label {
        id: modeLabel
        x: input.padding
        y: input.topPadding
        visible: input.mode !== ""
        text: input.mode
        font.bold: true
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
