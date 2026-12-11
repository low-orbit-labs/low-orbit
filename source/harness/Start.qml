import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import harness

// Once every tab is closed: a folder to work in, picked or one worked in before. With the keyboard, opening a folder is
// picked at first, and the arrows go to the rest. Once the window works in a folder, a new session there, or one of
// those saved there, the pinned first, each with buttons to pin and delete it, as the chatbot's start screen has its
// chats.
Item {
    id: start
    signal newTab(url folder)
    property url workspace
    readonly property Item first: workspace.toString() !== "" ? newSession : openFolder
    onVisibleChanged: if (visible) first.forceActiveFocus()
    onFirstChanged: if (visible) first.forceActiveFocus()
    Component.onCompleted: Qt.callLater(() => { if (visible) first.forceActiveFocus() })

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        visible: start.first === newSession
        spacing: 16

        // Codicons' add.
        StartButton {
            id: newSession
            Layout.alignment: Qt.AlignHCenter
            KeyNavigation.down: sessionSearch
            glyph: ""
            text: "New Session"
            onClicked: start.newTab(start.workspace)
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: savedColumn.implicitHeight + 8
            visible: {
                // Read so it follows the sessions changing, like the last being deleted.
                Sessions.folders;
                return start.first === newSession && Sessions.saved_in(start.workspace, "").some(row => row.target);
            }
            color: Theme.surface
            radius: 12

            // Typing finds sessions by their names, and Enter opens the first found.
            ColumnLayout {
                id: savedColumn
                anchors.fill: parent
                anchors.margins: 4
                spacing: 4

                FindField {
                    id: sessionSearch
                    Layout.fillWidth: true
                    KeyNavigation.up: newSession
                    KeyNavigation.down: savedSessions
                    onAccepted: {
                        const first = savedSessions.rows.find(row => row.target);
                        if (first)
                            start.newTab(first.target);
                    }
                }

                PopupList {
                    id: savedSessions
                    above: sessionSearch
                    rows: {
                        // Read so the rows follow the sessions changing, like one being deleted.
                        Sessions.folders;
                        return start.first === newSession ? Sessions.saved_in(start.workspace, sessionSearch.text) : [];
                    }
                    onPicked: row => row.action ? Sessions.act(row.action, row.workspace) : start.newTab(row.target)
                    onActed: (row, name) => Sessions.act(name, row.target)
                }
            }
        }
    }

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        visible: start.first === openFolder
        spacing: 16

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 16

            // Codicons' folder-opened.
            StartButton {
                id: openFolder
                glyph: ""
                text: "Open Folder"
                KeyNavigation.right: openConnection
                KeyNavigation.down: recent
                onClicked: folderDialog.open()
            }

            // Font Awesome's globe.
            StartButton {
                id: openConnection
                glyph: ""
                text: "Open Remote"
                KeyNavigation.left: openFolder
                KeyNavigation.down: recent
                onClicked: hostList.open()
            }
        }

        // Why the folder picked can't be worked in, like the home folder.
        Label {
            id: problemLabel
            Layout.fillWidth: true
            visible: text !== ""
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            color: Theme.red
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: recentColumn.implicitHeight + 8
            visible: Sessions.folders.length > 0
            color: Theme.surface
            radius: 12

            ColumnLayout {
                id: recentColumn
                anchors.fill: parent
                anchors.margins: 4

                // One on another machine logs in first, with no password, which shows the login box only if one's needed.
                PopupList {
                    id: recent
                    above: openFolder
                    rows: Sessions.folders
                    onPicked: row => {
                        if (!row.remote) {
                            start.newTab(row.target);
                            return;
                        }
                        const given = Hosts.fields(row.target);
                        hostForm.ask(given.user, given.server, given.folder, false);
                        Hosts.open(given.user, given.server, "", given.folder);
                    }
                }
            }
        }
    }

    FolderDialog {
        id: folderDialog
        title: "Open Folder"
        onAccepted: {
            problemLabel.text = Sessions.problem(selectedFolder);
            if (problemLabel.text === "")
                start.newTab(selectedFolder);
        }
    }

    // The machines logged in to, then the login box. The box stays open while it logs in; closed before, it gives the
    // login up.
    StatusPopup {
        id: hostList
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        focus: true
        onAboutToShow: hostRows.rows = Hosts.connections()
        onOpened: hostRows.forceActiveFocus()

        PopupList {
            id: hostRows
            onPicked: row => {
                hostList.close();
                hostForm.ask(row.user ?? "", row.server ?? "", "", !row.new);
            }
        }
    }

    StatusPopup {
        id: hostForm
        // Whether it's a machine logged in to already, which needs no password.
        property bool known: false
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: 420
        focus: true
        onOpened: (user.text === "" ? user : known ? folder : password).forceActiveFocus()
        onClosed: if (Hosts.connecting) Hosts.cancel()

        function ask(givenUser, givenServer, givenFolder, isKnown) {
            Hosts.forget_problem();
            known = isKnown;
            user.text = givenUser;
            server.text = givenServer;
            password.clear();
            folder.text = givenFolder;
            open();
        }

        function go() {
            Hosts.open(user.text, server.text, password.text, folder.text);
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 8
            spacing: 8
            enabled: !Hosts.connecting

            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                // The server gets more of the row, as it's usually the longer.
                FindField {
                    id: user
                    Layout.fillWidth: true
                    Layout.preferredWidth: 2
                    placeholderText: "username"
                    readOnly: hostForm.known
                    onAccepted: hostForm.go()
                }

                Label {
                    text: "@"
                    color: Theme.muted
                }

                FindField {
                    id: server
                    Layout.fillWidth: true
                    Layout.preferredWidth: 3
                    placeholderText: "server"
                    readOnly: hostForm.known
                    onAccepted: hostForm.go()
                }
            }

            FindField {
                id: password
                Layout.fillWidth: true
                visible: !hostForm.known
                placeholderText: "password"
                echoMode: TextInput.Password
                onAccepted: hostForm.go()
            }

            FindField {
                id: folder
                Layout.fillWidth: true
                placeholderText: "folder there, or home"
                onAccepted: hostForm.go()
            }

            // How the login goes: muted while it's under way, and red with why it failed.
            Label {
                Layout.fillWidth: true
                visible: text !== ""
                text: Hosts.connecting ? "Connecting…" : Hosts.problem
                color: Hosts.connecting ? Theme.muted : Theme.red
                wrapMode: Text.Wrap
            }
        }
    }

    Connections {
        target: Hosts

        function onOpened(target) {
            hostForm.close();
            start.newTab(target);
        }
    }
}
