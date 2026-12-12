import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui

// The terminal's popups that aren't its status bar's: those /ssh opens.
Item {
    id: popups
    required property var tab
    readonly property var status: tab.session.status

    // Opens the action's popup. Returns false for an action that isn't one of its own.
    function open(action, query) {
        if (action !== "ssh")
            return false;
        connections.open();
        return true;
    }

    // /ssh's list of machines. Picking "New connection" swaps it for the login box. Each popup stays open while it logs
    // in, and closing it then cancels the login.
    CenteredPopup {
        id: connections
        onAboutToShow: {
            popups.status.forget_problem();
            connectionList.rows = popups.status.connections();
        }
        onOpened: connectionList.forceActiveFocus()
        onClosed: if (popups.status.connecting) popups.status.cancel_login()

        RowList {
            id: connectionList
            enabled: !popups.status.connecting
            onPicked: row => {
                if (row.new) {
                    connections.close();
                    login.open();
                } else {
                    popups.status.go_to(row.arguments);
                }
            }
        }

        LoginNote {
            status: popups.status
        }
    }

    // The login box for a new connection. The server may end with :port, and an empty password logs in with keys. Enter
    // logs in.
    CenteredPopup {
        id: login
        width: 400
        onAboutToShow: {
            popups.status.forget_problem();
            user.clear();
            server.clear();
            password.clear();
        }
        onOpened: user.forceActiveFocus()
        onClosed: if (popups.status.connecting) popups.status.cancel_login()

        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 8
            spacing: 8
            enabled: !popups.status.connecting

            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                // The server gets more of the row, as it's usually the longer.
                Field {
                    id: user
                    Layout.fillWidth: true
                    Layout.preferredWidth: 2
                    placeholderText: "username"
                    onAccepted: popups.status.log_in(user.text, server.text, password.text)
                }

                Label {
                    text: "@"
                    color: Theme.muted
                }

                Field {
                    id: server
                    Layout.fillWidth: true
                    Layout.preferredWidth: 3
                    placeholderText: "server"
                    onAccepted: popups.status.log_in(user.text, server.text, password.text)
                }
            }

            Field {
                id: password
                Layout.fillWidth: true
                placeholderText: "password"
                echoMode: TextInput.Password
                onAccepted: popups.status.log_in(user.text, server.text, password.text)
            }
        }

        LoginNote {
            status: popups.status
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
        target: popups.status

        function onLogged_in() {
            connections.close();
            login.close();
        }
    }
}
