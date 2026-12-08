import QtQuick
import QtQuick.Controls

Frame {
    id: block
    required property string command

    background: Rectangle {
        color: Theme.surface
        border.color: Theme.border
        radius: 6
    }

    Label {
        width: parent.width
        text: block.command
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    }
}
