import QtQuick
import QtQuick.Controls

TextArea {
    id: input
    signal submitted(string text)
    placeholderText: "Your command"

    Keys.onPressed: event => {
        const enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter;
        if (enter && !(event.modifiers & Qt.ShiftModifier)) {
            input.submitted(input.text);
            input.clear();
            event.accepted = true;
        }
    }
}
