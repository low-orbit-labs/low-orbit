import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import gui

// Once every tab is closed: a new one, in the home folder or one you pick. With the keyboard, the home folder is picked
// at first, and the arrows go between the two.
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
