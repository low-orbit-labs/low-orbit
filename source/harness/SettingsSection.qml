import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import harness

// The harness's sections of the Settings page: the program that /git opens a session's changes in, picked from those
// found installed, or any other with Other…, and whether old sessions are deleted.
ColumnLayout {
    spacing: 16

    PageSection {
        title: "Apps"

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Diff app"
            }

            ComboBox {
                id: box
                readonly property var options: DiffApps.diff_apps.concat([{ id: null, name: "Other…" }])
                Layout.preferredWidth: 360
                model: options
                textRole: "name"
                valueRole: "id"
                currentIndex: options.findIndex(option => option.id === DiffApps.diff_app)
                onActivated: currentValue === null ? dialog.open() : DiffApps.set_diff_app(currentValue)

                // Picking Other… moved the box off the program that's set, so this binds it to that program again.
                function followSetting() {
                    currentIndex = Qt.binding(() => options.findIndex(option => option.id === DiffApps.diff_app));
                }
            }

            FileDialog {
                id: dialog
                title: "Pick the diff app's program"
                onAccepted: {
                    DiffApps.set_diff_app(DiffApps.get_path(selectedFile));
                    box.followSetting();
                }
                onRejected: box.followSetting()
            }
        }
    }

    PageSection {
        title: "Sessions"

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Delete unpinned sessions after 30 days"
            }

            SettingsSwitch {
                checked: RecentWorkspaces.deletes_old
                onToggled: RecentWorkspaces.set_deletes_old(checked)
            }
        }
    }
}
