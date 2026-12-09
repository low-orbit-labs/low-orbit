pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.VectorImage

// The window draws its own frame, so this is its title bar: the logo, the title and the window's buttons.
Rectangle {
    id: titleBar
    required property url logo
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
        height: parent.height * 0.5
        width: height * implicitWidth / implicitHeight
        source: titleBar.logo
        fillMode: VectorImage.PreserveAspectFit
        preferredRendererType: VectorImage.CurveRenderer
    }

    Label {
        anchors.centerIn: parent
        text: titleBar.Window.window.title
        color: Theme.muted
    }

    RowLayout {
        id: buttons
        anchors.right: parent.right
        anchors.rightMargin: 4
        anchors.verticalCenter: parent.verticalCenter
        spacing: 0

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
