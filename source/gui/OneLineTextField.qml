import QtQuick
import QtQuick.Controls

TextField {
    id: oneLineTextField

    background: Rectangle {
        color: Theme.base
        border.color: oneLineTextField.activeFocus ? Theme.accent : Theme.border
        radius: 8
    }
}
