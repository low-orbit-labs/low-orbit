import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PageView {
    id: page
    // The app's own section, if it has one, like the terminal's apps for /editor and /harness.
    property url section
    title: "Settings"

    Section {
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
                onActivated: index => Theme.choose(Theme.names[index])
            }
        }

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Font"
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

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: page.section
    }
}
