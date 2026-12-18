import QtQuick
import QtQuick.Controls

Switch {
    id: settingsSwitch

    indicator: Rectangle {
        implicitWidth: 36
        implicitHeight: 20
        x: settingsSwitch.leftPadding
        y: settingsSwitch.topPadding + (settingsSwitch.availableHeight - height) / 2
        radius: height / 2
        color: settingsSwitch.checked ? Theme.accent : Theme.base
        border.color: settingsSwitch.visualFocus ? Theme.text : settingsSwitch.checked ? Theme.accent : Theme.border

        Rectangle {
            width: 14
            height: 14
            radius: width / 2
            anchors.verticalCenter: parent.verticalCenter
            x: settingsSwitch.checked ? parent.width - width - 3 : 3
            color: settingsSwitch.checked ? Theme.base : Theme.muted

            Behavior on x {
                NumberAnimation {
                    duration: 120
                }
            }
        }
    }
}
