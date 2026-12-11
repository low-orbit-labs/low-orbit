import QtQuick
import QtQuick.Controls

// Opens in the middle of the window, like the machines to log in to.
PopupBox {
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: 320
}
