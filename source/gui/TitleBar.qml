pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.VectorImage

// The window draws its own frame, so this is its title bar: the logo, what the current tab works in, the search button,
// the gear menu and the window's buttons.
Rectangle {
    id: titleBar
    required property url logo
    // The logo for a light theme: black where the other is white.
    required property url lightLogo
    // Whether the current tab has text to find, which pages, like Settings, don't.
    property bool findable: false
    // What the current tab works in, like the harness's folder, shown in the middle; empty for nothing.
    property string location: ""
    // The window's buttons, which the find bar drops from.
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
        palette.buttonText: !enabled ? Theme.border : hovered ? Theme.text : Theme.muted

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
        source: Theme.light ? titleBar.lightLogo : titleBar.logo
        fillMode: VectorImage.PreserveAspectFit
        preferredRendererType: VectorImage.CurveRenderer
    }

    // Kept clear of the buttons' width on both sides, so it stays centered. A long location is elided in the middle.
    Label {
        anchors.centerIn: parent
        width: Math.min(implicitWidth, parent.width - 2 * (buttons.width + 16))
        visible: titleBar.location !== ""
        text: titleBar.location
        color: Theme.muted
        elide: Text.ElideMiddle
        horizontalAlignment: Text.AlignHCenter
    }

    RowLayout {
        id: buttons
        anchors.right: parent.right
        anchors.rightMargin: 4
        anchors.verticalCenter: parent.verticalCenter
        spacing: 0

        // Codicons' search.
        WindowButton {
            text: "\uea6d"
            enabled: titleBar.findable
            onClicked: titleBar.find()
        }

        // Codicons' settings-gear.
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

                Action {
                    text: "AI"
                    onTriggered: titleBar.openPage("ai")
                }
            }
        }

        // Nerd Fonts' codicons for minimize, maximize or restore, and close.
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
}
