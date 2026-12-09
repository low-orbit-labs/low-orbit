import QtQuick
import QtQuick.Controls

// A field to type what to find in, like the find bar's.
TextField {
    id: field

    background: Rectangle {
        color: Theme.base
        border.color: field.activeFocus ? Theme.accent : Theme.border
        radius: 8
    }
}
