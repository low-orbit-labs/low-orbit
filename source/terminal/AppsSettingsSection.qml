import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import gui
import terminal

// The terminal's settings on the Settings page: the shell that new tabs run and the programs that /editor and /harness
// open. Each is one of those found installed, or any program picked with Other….
SettingsSection {
    title: "Apps"

    component AppRow: RowLayout {
        id: row
        required property string label
        required property var options
        required property string picked
        signal programPicked(string program)
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: row.label
        }

        ComboBox {
            id: box
            readonly property var listed: row.options.concat([{ id: null, name: "Other…" }])
            Layout.preferredWidth: 360
            model: listed
            textRole: "name"
            valueRole: "id"
            currentIndex: listed.findIndex(option => option.id === row.picked)
            onActivated: currentValue === null ? dialog.open() : row.programPicked(currentValue)

            // Picking Other… left the box on that entry, so this puts it back on the program that's set.
            function followSetting() {
                currentIndex = Qt.binding(() => listed.findIndex(option => option.id === row.picked));
            }
        }

        FileDialog {
            id: dialog
            title: `Pick the ${row.label.toLowerCase()}'s program`
            onAccepted: {
                row.programPicked(Apps.get_path(selectedFile));
                box.followSetting();
            }
            onRejected: box.followSetting()
        }
    }

    AppRow {
        label: "Shell"
        options: Apps.shells
        picked: Apps.shell
        onProgramPicked: program => Apps.set_shell(program)
    }

    AppRow {
        label: "Editor"
        options: Apps.editors
        picked: Apps.editor
        onProgramPicked: program => Apps.set_editor(program)
    }

    AppRow {
        label: "Harness"
        options: Apps.harnesses
        picked: Apps.harness
        onProgramPicked: program => Apps.set_harness(program)
    }
}
