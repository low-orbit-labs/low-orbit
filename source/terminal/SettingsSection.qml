import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import terminal

// The terminal's settings on the Settings page: the shell that new tabs run and the programs that /editor and /harness
// open. Each is one of those found installed, or any program picked with Other….
PageSection {
    title: "Apps"

    component AppRow: RowLayout {
        id: row
        required property string label
        required property var choices
        required property string chosen
        signal chose(string program)
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: row.label
        }

        ComboBox {
            id: box
            readonly property var options: row.choices.concat([{ id: null, name: "Other…" }])
            Layout.preferredWidth: 360
            model: options
            textRole: "name"
            valueRole: "id"
            currentIndex: options.findIndex(option => option.id === row.chosen)
            onActivated: currentValue === null ? dialog.open() : row.chose(currentValue)

            // Picking Other… left the box on that entry, so this puts it back on the program that's set.
            function followSetting() {
                currentIndex = Qt.binding(() => options.findIndex(option => option.id === row.chosen));
            }
        }

        FileDialog {
            id: dialog
            title: `Pick the ${row.label.toLowerCase()}'s program`
            onAccepted: {
                row.chose(Apps.get_path(selectedFile));
                box.followSetting();
            }
            onRejected: box.followSetting()
        }
    }

    AppRow {
        label: "Shell"
        choices: Apps.shells
        chosen: Apps.shell
        onChose: program => Apps.set_shell(program)
    }

    AppRow {
        label: "Editor"
        choices: Apps.editors
        chosen: Apps.editor
        onChose: program => Apps.set_editor(program)
    }

    AppRow {
        label: "Harness"
        choices: Apps.harnesses
        chosen: Apps.harness
        onChose: program => Apps.set_harness(program)
    }
}
