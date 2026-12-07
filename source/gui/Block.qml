import QtQuick
import QtQuick.Controls

Frame {
    id: block
    required property string command

    Label {
        width: parent.width
        text: block.command
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    }
}
