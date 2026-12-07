pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    required property var tabs
    width: 900
    height: 600
    visible: true
    title: Qt.application.name

    header: RowLayout {
        spacing: 0

        TabBar {
            id: tabBar
            Layout.fillWidth: true

            Repeater {
                model: window.tabs

                TabButton {
                    id: tabButton
                    required property var session
                    required property int index
                    text: session.name
                    width: Math.min(200, tabBar.width / tabBar.count)
                    focusPolicy: Qt.NoFocus

                    contentItem: RowLayout {
                        spacing: 4

                        Label {
                            Layout.fillWidth: true
                            text: tabButton.text
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                        }

                        ToolButton {
                            text: "×"
                            padding: 2
                            focusPolicy: Qt.NoFocus
                            onClicked: window.tabs.close(tabButton.index)
                        }
                    }
                }
            }
        }

        ToolButton {
            text: "+"
            focusPolicy: Qt.NoFocus
            onClicked: {
                window.tabs.add();
                tabBar.currentIndex = tabBar.count - 1;
            }
        }
    }

    StackLayout {
        anchors.fill: parent
        currentIndex: tabBar.currentIndex

        Repeater {
            model: window.tabs

            Tab {
                focus: StackLayout.isCurrentItem
            }
        }
    }
}
