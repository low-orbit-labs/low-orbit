import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import harness

// The harness's own settings on the Settings page: the program that /git opens a session's changes in, from those
// found installed or any other picked with Other….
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

            // Picking Other… moved it there, away from the program set.
            function follow() {
                currentIndex = Qt.binding(() => options.findIndex(option => option.id === DiffApps.diff_app));
            }
        }

        FileDialog {
            id: dialog
            title: "Pick the diff app's program"
            onAccepted: {
                DiffApps.set_diff_app(DiffApps.path(selectedFile));
                box.follow();
            }
            onRejected: box.follow()
        }
    }
}
