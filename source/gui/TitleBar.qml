pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.VectorImage

Rectangle {
    id: titleBar
    required property url darkLogo
    required property url lightLogo
    property bool findIconIsVisible: false
    property string workspaceName: ""
    readonly property alias windowButtons: buttons
    signal openPage(string kind)
    signal find()
    readonly property bool maximized: Window.window.visibility === Window.Maximized
    implicitHeight: buttons.implicitHeight + 8
    color: Theme.chrome

    function toggleMaximized() {
        if (maximized)
            Window.window.showNormal();
        else
            Window.window.showMaximized();
    }

    component WindowButton: ToolButton {
        id: windowButton
        implicitWidth: implicitHeight
        focusPolicy: Qt.NoFocus
        palette.buttonText: hovered ? Theme.text : Theme.muted

        background: Rectangle {
            color: windowButton.hovered ? Theme.surface : "transparent"
            radius: 8
        }
    }

    DragHandler {
        target: null
        onActiveChanged: if (active) titleBar.Window.window.startSystemMove()
    }

    TapHandler {
        gesturePolicy: TapHandler.DragThreshold
        onDoubleTapped: titleBar.toggleMaximized()
    }

    VectorImage {
        anchors.left: parent.left
        anchors.leftMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        height: parent.height * 0.75
        width: height * implicitWidth / implicitHeight
        source: Theme.light ? titleBar.lightLogo : titleBar.darkLogo
        fillMode: VectorImage.PreserveAspectFit
        preferredRendererType: VectorImage.CurveRenderer
    }

    // Workspace (in middle of bar)
    Label {
        anchors.centerIn: parent
        width: Math.min(implicitWidth, parent.width - 2 * (buttons.width + 16))
        visible: titleBar.workspaceName !== ""
        text: titleBar.workspaceName
        color: Theme.muted
        elide: Text.ElideRight
        horizontalAlignment: Text.AlignHCenter
    }

    RowLayout {
        id: buttons
        anchors.right: parent.right
        anchors.rightMargin: 4
        anchors.verticalCenter: parent.verticalCenter
        spacing: 0

        // Update, once a newer version is out: downloads it, then restarts into it
        WindowButton {
            id: updateButton
            implicitWidth: implicitContentWidth + leftPadding + rightPadding
            horizontalPadding: 10
            topInset: 3
            bottomInset: 3
            Layout.rightMargin: 4
            visible: Updates.available
            enabled: Updates.progress === -1
            text: Updates.downloaded ? "Restart" : Updates.progress === -1 ? "Update" : `Updating ${Updates.progress}%`
            palette.buttonText: Theme.accent
            onClicked: {
                if (Updates.downloaded) {
                    Updates.restart();
                    titleBar.Window.window.close();
                } else {
                    Updates.download();
                }
            }

            background: Rectangle {
                color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, updateButton.hovered ? 0.3 : 0.15)
                radius: height / 2
            }
        }

        // Find
        WindowButton {
            text: "\uea6d"
            visible: titleBar.findIconIsVisible
            onClicked: titleBar.find()
        }

        // Settings and keybindings
        WindowButton {
            id: gear
            Layout.rightMargin: 8
            text: "\ueb51"
            onClicked: gearMenu.open()

            Menu {
                id: gearMenu
                x: gear.width - width
                y: gear.height
                padding: 4
                palette.highlightedText: Theme.text

                background: Rectangle {
                    implicitWidth: 180
                    color: Theme.surface
                    border.color: Theme.border
                    radius: 12
                }

                delegate: MenuItem {
                    id: menuItem

                    background: Rectangle {
                        radius: 8
                        color: menuItem.highlighted ? Qt.tint(Theme.surface, Qt.rgba(Theme.border.r, Theme.border.g, Theme.border.b, 0.5)) : "transparent"
                    }
                }

                Action {
                    text: "Settings"
                    onTriggered: titleBar.openPage("settings")
                }

                Action {
                    text: "Keybindings"
                    onTriggered: titleBar.openPage("keybindings")
                }
            }
        }

        WindowButton {
            text: ""
            onClicked: titleBar.Window.window.showMinimized()
        }

        WindowButton {
            text: titleBar.maximized ? "" : ""
            onClicked: titleBar.toggleMaximized()
        }

        WindowButton {
            text: ""
            onClicked: titleBar.Window.window.close()
        }
    }

    ErrorPopup {
        id: updateErrorPopup
    }

    Connections {
        target: Updates

        function onDownload_failed(reason) {
            updateErrorPopup.show(reason);
        }
    }
}
