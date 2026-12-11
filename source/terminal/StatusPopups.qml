import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The terminal's popups for its status bar.
Item {
    required property var bar

    function open(action, segment) {
        if (action === "ssh") {
            connections.open();
            return;
        }
        if (action.startsWith("program:")) {
            programList.rows = bar.status.program(action.slice("program:".length));
            program.openAbove(segment);
            return;
        }
        ({ files: explorer, git: changes })[action]?.openAbove(segment);
    }

    // Folders and files, as a tree from the shell's folder: a folder's triangle opens or closes it, clicking another folder
    // goes into it with cd, clicking a file puts its path in the input, and .. starts the tree a folder higher.
    StatusPopup {
        id: explorer

        PopupList {
            // Listed only while open, so it's fresh each time, and a big folder isn't listed for nothing.
            rows: explorer.visible ? bar.status.entries : []
            tree: true
            maximumHeight: explorer.roomAbove(bar)
            onPicked: row => {
                if (row.up) {
                    bar.status.up();
                    return;
                }
                explorer.close();
                if (!row.folder)
                    bar.insertText(row.insert);
                else if (!row.current)
                    bar.runCommand("cd " + row.insert);
            }
            onToggled: row => bar.status.toggle(row.path)
        }
    }

    // Where a toolchain's program is, like the python that gave its version; a path is put in the input.
    StatusPopup {
        id: program
        width: 440

        PopupList {
            id: programList
            onPicked: row => {
                program.close();
                bar.insertText(row.insert);
            }
        }
    }

    // The repository's changed files, grouped as git status groups them; a file's path is put in the input.
    StatusPopup {
        id: changes

        PopupList {
            rows: changes.visible ? bar.status.changes : []
            onPicked: row => {
                changes.close();
                bar.insertText(row.insert);
            }
        }
    }

    // /ssh's machines, then the login box in their place. Each stays open while it logs in; closed before, it gives the
    // login up.
    StatusPopup {
        id: connections
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        focus: true
        onAboutToShow: {
            bar.status.forget_problem();
            connectionList.rows = bar.status.connections();
        }
        onOpened: connectionList.forceActiveFocus()
        onClosed: if (bar.status.connecting) bar.status.cancel_login()

        PopupList {
            id: connectionList
            enabled: !bar.status.connecting
            onPicked: row => {
                if (row.new) {
                    connections.close();
                    login.open();
                } else {
                    bar.status.go_to(row.arguments);
                }
            }
        }

        LoginNote {
            status: bar.status
        }
    }

    // A new connection: user @ server, where the server may end with :port, and the password, empty to log in with keys.
    // Enter logs in.
    StatusPopup {
        id: login
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: 400
        focus: true
        onAboutToShow: {
            bar.status.forget_problem();
            user.clear();
            server.clear();
            password.clear();
        }
        onOpened: user.forceActiveFocus()
        onClosed: if (bar.status.connecting) bar.status.cancel_login()

        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 8
            spacing: 8
            enabled: !bar.status.connecting

            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                // The server gets more of the row, as it's usually the longer.
                FindField {
                    id: user
                    Layout.fillWidth: true
                    Layout.preferredWidth: 2
                    placeholderText: "username"
                    onAccepted: bar.status.log_in(user.text, server.text, password.text)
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
                    onAccepted: bar.status.log_in(user.text, server.text, password.text)
                }
            }

            FindField {
                id: password
                Layout.fillWidth: true
                placeholderText: "password"
                echoMode: TextInput.Password
                onAccepted: bar.status.log_in(user.text, server.text, password.text)
            }
        }

        LoginNote {
            status: bar.status
        }
    }

    // How a login goes: muted while it's under way, and red with why it failed.
    component LoginNote: Label {
        required property var status
        Layout.fillWidth: true
        Layout.margins: 8
        Layout.topMargin: 0
        visible: text !== ""
        text: status.connecting ? "Connecting…" : status.login_problem
        color: status.connecting ? Theme.muted : Theme.red
        wrapMode: Text.Wrap
    }

    Connections {
        target: bar.status

        function onLogged_in() {
            connections.close();
            login.close();
        }
    }
}
