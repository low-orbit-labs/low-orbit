import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: tab
    required property var session

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 8
            clip: true
            spacing: 8
            model: tab.session.blocks
            onCountChanged: Qt.callLater(positionViewAtEnd)
            ScrollBar.vertical: ScrollBar {}

            delegate: Block {
                width: ListView.view.width
            }
        }

        InputBox {
            id: inputBox
            Layout.fillWidth: true
            Layout.margins: 8
            focus: true
            mode: tab.session.mode
            onSubmitted: text => tab.session.submit(text)
            onSwitchMode: tab.session.toggle_mode()
            onEscaped: tab.session.escape()
        }

        StatusBar {
            Layout.fillWidth: true
            hook: () => tab.session.status()
        }
    }

    Connections {
        target: tab.session

        function onFill(text) {
            inputBox.fill(text);
        }
    }
}
