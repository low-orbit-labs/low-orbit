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

    palette {
        window: Theme.base
        windowText: Theme.text
        base: Theme.base
        text: Theme.text
        button: Theme.chrome
        buttonText: Theme.text
        highlight: Theme.accent
        highlightedText: Theme.base
        placeholderText: Theme.muted
        mid: Theme.border
        dark: Theme.muted
        link: Theme.accent
    }

    header: RowLayout {
        id: headerRow
        spacing: 0

        TabBar {
            id: tabBar
            readonly property real tabWidth: Math.min(200, (headerRow.width - newTab.width - leftPadding - rightPadding - spacing * (count - 1)) / count)
            readonly property color raisedColor: Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5))
            topPadding: 6
            leftPadding: 8
            rightPadding: 4
            spacing: 4
            background: null

            Repeater {
                model: window.tabs

                TabButton {
                    id: tabButton
                    required property var session
                    required property int index
                    text: session.name
                    width: tabBar.tabWidth
                    verticalPadding: 4
                    horizontalPadding: 8
                    focusPolicy: Qt.NoFocus

                    background: Rectangle {
                        color: tabButton.checked ? tabBar.raisedColor : Theme.surface
                        radius: 8
                    }

                    contentItem: RowLayout {
                        spacing: 4

                        Label {
                            Layout.fillWidth: true
                            text: tabButton.text
                            color: tabButton.checked ? Theme.text : Theme.muted
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                        }

                        ToolButton {
                            readonly property bool shown: tabButton.checked || tabButton.hovered
                            opacity: shown ? 1 : 0
                            enabled: shown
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
            id: newTab
            Layout.topMargin: tabBar.topPadding
            Layout.preferredHeight: tabBar.height - tabBar.topPadding
            Layout.preferredWidth: Layout.preferredHeight
            palette.buttonText: Theme.muted
            text: "+"
            focusPolicy: Qt.NoFocus

            background: Rectangle {
                color: newTab.hovered ? tabBar.raisedColor : Theme.surface
                radius: 8
            }
            onClicked: {
                window.tabs.add();
                tabBar.currentIndex = tabBar.count - 1;
            }
        }

        Item {
            Layout.fillWidth: true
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
