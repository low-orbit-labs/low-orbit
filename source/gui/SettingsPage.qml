import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PageView {
    id: page
    // The app's own section, if it has one, like the terminal's apps for /editor and /harness.
    property url section
    title: "Settings"

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: page.section
    }

    PageSection {
        title: "Sounds"

        RowLayout {
            Layout.fillWidth: true

            Label {
                Layout.fillWidth: true
                text: "Sound effects"
            }

            SettingsSwitch {
                checked: Sounds.enabled
                onToggled: Sounds.set_enabled(checked)
            }
        }

        RowLayout {
            Layout.fillWidth: true
            enabled: Sounds.enabled

            Label {
                Layout.fillWidth: true
                text: "Volume"
            }

            // The volume is saved when the slider is let go of or moved by keys, and a sound plays at that volume.
            Slider {
                id: volume
                Layout.preferredWidth: 260
                from: 0
                to: 100
                stepSize: 1
                value: Sounds.volume

                function saveVolume() {
                    Sounds.set_volume(Math.round(volume.value));
                    Sounds.play("done");
                }

                onMoved: if (!pressed) saveVolume()
                onPressedChanged: if (!pressed) saveVolume()
            }
        }
    }

    PageSection {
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
}
