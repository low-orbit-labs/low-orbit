import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsSection {
    title: "Appearance"

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Theme"
        }

        ComboBox {
            Layout.preferredWidth: 260
            model: Theme.names
            currentIndex: Theme.names.indexOf(Theme.name)
            onActivated: index => Theme.pick(Theme.names[index])
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Monospace font"
        }

        ComboBox {
            Layout.preferredWidth: 260
            model: Fonts.families
            currentIndex: Fonts.families.indexOf(Fonts.font.family)
            onActivated: index => Fonts.set_family(Fonts.families[index])
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Prose font"
        }

        ComboBox {
            Layout.preferredWidth: 260
            model: Fonts.prose_families
            currentIndex: Fonts.prose_families.indexOf(Fonts.prose.family)
            onActivated: index => Fonts.set_prose_family(Fonts.prose_families[index])
        }
    }

    RowLayout {
        Layout.fillWidth: true

        Label {
            Layout.fillWidth: true
            text: "Font size"
        }

        SpinBox {
            from: 6
            to: 32
            value: Fonts.font.pointSize
            editable: true
            onValueModified: Fonts.set_size(value)
        }
    }
}
