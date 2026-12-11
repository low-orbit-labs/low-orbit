import QtQuick
import QtQuick.Controls

// A one-line field to type in, like the find bar's, or a login's username.
TextField {
    id: field

    background: Rectangle {
        color: Theme.base
        border.color: field.activeFocus ? Theme.accent : Theme.border
        radius: 8
    }
}
