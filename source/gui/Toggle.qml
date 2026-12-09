import QtQuick
import QtQuick.Controls

// A switch for a setting, in the theme's colors: Fusion's own is square, and hard to see on a dark theme when it's off.
Switch {
    id: control

    indicator: Rectangle {
        implicitWidth: 36
        implicitHeight: 20
        x: control.leftPadding
        y: control.topPadding + (control.availableHeight - height) / 2
        radius: height / 2
        color: control.checked ? Theme.accent : Theme.base
        border.color: control.visualFocus ? Theme.text : control.checked ? Theme.accent : Theme.border

        Rectangle {
            width: 14
            height: 14
            radius: width / 2
            anchors.verticalCenter: parent.verticalCenter
            x: control.checked ? parent.width - width - 3 : 3
            color: control.checked ? Theme.base : Theme.muted

            Behavior on x {
                NumberAnimation {
                    duration: 120
                }
            }
        }
    }
}
