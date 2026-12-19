import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import gui

Item {
    id: start
    signal newTab(url folder)
    onVisibleChanged: if (visible) openHome.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) openHome.forceActiveFocus() })

    RowLayout {
        anchors.centerIn: parent
        spacing: 16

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
            KeyNavigation.right: openRemote
            glyph: ""
            text: "Open Directory"
            onClicked: folderDialog.open()
        }

        StartButton {
            id: openRemote
            Layout.preferredWidth: openDirectory.implicitWidth
            KeyNavigation.left: openDirectory
            glyph: "\uf0ac"
            text: "Open Remote"
            onClicked: start.newTab("ssh:")
        }
    }

    FolderDialog {
        id: folderDialog
        title: "Open Directory"
        onAccepted: start.newTab(selectedFolder)
    }
}
