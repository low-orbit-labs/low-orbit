import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import harness

// The page shown once every tab is closed. Until the window works in a folder, it offers a folder to open: a picked
// one, one on another machine, or one worked in before. After that, it offers a new session in the folder or one
// saved there, the pinned first, each with buttons to pin and delete it. The keyboard starts on the first button, and
// the arrows reach the rest.
Item {
    id: start
    signal newTab(url folder)
    property url workspace
    // The workspace's saved sessions, once the window works in a folder.
    readonly property var sessions: workspace.toString() !== "" ? RecentWorkspaces.get_sessions_at(workspace) : null
    readonly property Item first: workspace.toString() !== "" ? newSession : openFolder
    onVisibleChanged: focusFirst()
    // Later, because while the window loads the page counts as visible, even if a tab is about to cover it, and a
    // hidden button would keep the keyboard from the tab's input.
    onFirstChanged: Qt.callLater(focusFirst)
    Component.onCompleted: Qt.callLater(focusFirst)

    function focusFirst() {
        if (visible)
            first.forceActiveFocus();
    }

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
            visible: start.sessions !== null && start.sessions.rows.some(row => row.target)
            color: Theme.surface
            radius: 12

            // Typing finds sessions by what's in them, and Enter opens the first found.
            ColumnLayout {
                id: savedColumn
                anchors.fill: parent
                anchors.margins: 4
                spacing: 4

                OneLineTextField {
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

                RowList {
                    id: savedSessions
                    above: sessionSearch
                    rows: {
                        if (start.sessions === null)
                            return [];
                        // Read so the rows update when the sessions change, like when one is deleted.
                        start.sessions.rows;
                        return start.sessions.find_dialogues(sessionSearch.text);
                    }
                    onPicked: row => row.action === "delete_all" ? start.sessions.delete_all() : start.newTab(row.target)
                    onButtonClicked: (row, name) => start.sessions.click_row_button(name, row.target)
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

        // Why the picked folder can't be worked in, as when it's the home folder.
        Label {
            id: problemLabel
            Layout.fillWidth: true
            visible: text !== ""
            textFormat: Text.RichText
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            color: Theme.red
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: recentColumn.implicitHeight + 8
            visible: RecentWorkspaces.folders.length > 0
            color: Theme.surface
            radius: 12

            ColumnLayout {
                id: recentColumn
                anchors.fill: parent
                anchors.margins: 4

                // A folder on another machine logs in first, with no password. The login box shows meanwhile, and
                // stays open if that fails.
                RowList {
                    id: recent
                    above: openFolder
                    rows: RecentWorkspaces.folders
                    onPicked: row => {
                        if (!row.remote) {
                            start.newTab(row.target);
                            return;
                        }
                        const given = Hosts.get_fields(row.target);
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
            const problem = RecentWorkspaces.find_workspace_problem(selectedFolder);
            problemLabel.text = problem ? Markdown.render(problem) : "";
            if (problem === "")
                start.newTab(selectedFolder);
        }
    }

    // The list of machines logged in to, then the login box. The box stays open while it logs in, and closing it
    // cancels the login.
    CenteredPopup {
        id: hostList
        onOpened: hostRows.forceActiveFocus()

        RowList {
            id: hostRows
            rows: hostList.visible ? Hosts.list_connections() : []
            onPicked: row => {
                hostList.close();
                hostForm.ask(row.user ?? "", row.server ?? "", "", !row.new);
            }
        }
    }

    CenteredPopup {
        id: hostForm
        // Whether it's a machine logged in to already, which needs no password.
        property bool known: false
        width: 420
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

        function logIn() {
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
                OneLineTextField {
                    id: user
                    Layout.fillWidth: true
                    Layout.preferredWidth: 2
                    placeholderText: "username"
                    readOnly: hostForm.known
                    onAccepted: hostForm.logIn()
                }

                Label {
                    text: "@"
                    color: Theme.muted
                }

                OneLineTextField {
                    id: server
                    Layout.fillWidth: true
                    Layout.preferredWidth: 3
                    placeholderText: "server"
                    readOnly: hostForm.known
                    onAccepted: hostForm.logIn()
                }
            }

            OneLineTextField {
                id: password
                Layout.fillWidth: true
                visible: !hostForm.known
                placeholderText: "password"
                echoMode: TextInput.Password
                onAccepted: hostForm.logIn()
            }

            OneLineTextField {
                id: folder
                Layout.fillWidth: true
                placeholderText: "folder there, or home"
                onAccepted: hostForm.logIn()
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
