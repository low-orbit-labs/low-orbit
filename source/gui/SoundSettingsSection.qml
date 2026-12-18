import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsSection {
    title: "Sound"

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
