import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import harness

SettingsSection {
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

            // Picking Other…
            function followSetting() {
                currentIndex = Qt.binding(() => options.findIndex(option => option.id === DiffApps.diff_app));
            }
        }

        FileDialog {
            id: dialog
            title: "Pick the diff app"
            onAccepted: {
                DiffApps.set_diff_app(DiffApps.get_path(selectedFile));
                box.followSetting();
            }
            onRejected: box.followSetting()
        }
    }
}
