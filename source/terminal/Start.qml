import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import gui

// Shown once every tab is closed. It opens a new tab in the home folder or in a folder the user picks. Open Home has
// the focus at first, and the arrow keys move between the two buttons.
Item {
    id: start
    // An empty folder is the home folder.
    signal newTab(url folder)
    onVisibleChanged: if (visible) openHome.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) openHome.forceActiveFocus() })

    RowLayout {
        anchors.centerIn: parent
        spacing: 16

        // Codicons' home and folder-opened.
        StartButton {
            id: openHome
            Layout.preferredWidth: openDirectory.implicitWidth
            KeyNavigation.right: openDirectory
            glyph: ""
            text: "Open Home"
            onClicked: start.newTab("")
        }

        StartButton {
            id: openDirectory
            KeyNavigation.left: openHome
            glyph: ""
            text: "Open Directory"
            onClicked: folderDialog.open()
        }
    }

    FolderDialog {
        id: folderDialog
        title: "Open Directory"
        onAccepted: start.newTab(selectedFolder)
    }
}
