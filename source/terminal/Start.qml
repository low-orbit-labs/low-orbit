import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import gui

// Once every tab is closed: a new one, in the home folder or one you pick.
Item {
    id: start
    // An empty folder is the home folder.
    signal newTab(url folder)

    RowLayout {
        anchors.centerIn: parent
        spacing: 16

        // Codicons' home and folder-opened.
        StartButton {
            Layout.preferredWidth: openDirectory.implicitWidth
            glyph: ""
            text: "Open Home"
            onClicked: start.newTab("")
        }

        StartButton {
            id: openDirectory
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
