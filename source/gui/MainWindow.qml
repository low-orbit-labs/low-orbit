pragma ComponentBehavior: Bound

import QtQml.Models
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes

ApplicationWindow {
    id: window
    required property var tabs
    required property url logo
    // The app's own view for once every tab is closed, which asks for a tab with its newTab signal.
    required property url start
    width: 900
    height: 600
    visible: true
    title: Qt.application.name
    flags: Qt.Window | Qt.FramelessWindowHint
    font: Fonts.font

    // New tabs open just right of the current one. What the target opens, like a folder, is up to the app, which also
    // decides what a tab with none opens.
    function newTab(target) {
        tabBar.currentIndex = window.tabs.add(tabBar.currentIndex + 1, target ?? "");
    }

    // Opens a page, like Settings, as a tab, or goes to it if it's open.
    function openPage(kind) {
        tabBar.currentIndex = window.tabs.open_page(kind, tabBar.currentIndex + 1);
    }

    // Whether the current tab has text to find, which pages, like Settings, don't.
    readonly property bool findable: !!tabBar.currentItem && !!tabBar.currentItem.session.blocks

    function find() {
        pages.itemAt(tabBar.currentIndex).find();
    }

    // Text is set for each group, since setting it for all at once would cover the disabled group's, below.
    palette {
        window: Theme.base
        active.windowText: Theme.text
        inactive.windowText: Theme.text
        base: Theme.base
        active.text: Theme.text
        inactive.text: Theme.text
        button: Theme.chrome
        active.buttonText: Theme.text
        inactive.buttonText: Theme.text
        highlight: Theme.accent
        highlightedText: Theme.base
        placeholderText: Theme.muted
        mid: Theme.border
        dark: Theme.muted
        link: Theme.accent
        disabled.buttonText: Theme.muted
        disabled.text: Theme.muted
        disabled.windowText: Theme.muted
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        TitleBar {
            id: titleBar
            Layout.fillWidth: true
            logo: window.logo
            findable: window.findable
            onOpenPage: kind => window.openPage(kind)
            onFind: window.find()
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 0

            TabBar {
                id: tabBar
                readonly property real tabWidth: Math.min(200, (window.width - newTab.width - leftPadding - rightPadding - spacing * (count - 1)) / count)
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
                        // The exit status of a command that ended while you were in another tab, until you come back; -1 for none.
                        property int unseen: -1
                        text: session.name
                        width: tabBar.tabWidth
                        verticalPadding: 4
                        horizontalPadding: 8
                        focusPolicy: Qt.NoFocus
                        onCheckedChanged: if (checked) unseen = -1

                        // Only sessions that run commands, like the terminal's, say when one ends.
                        Connections {
                            target: tabButton.session
                            ignoreUnknownSignals: true

                            function onFinished(status) {
                                // A failure stays until you've seen it, even if a later command succeeds.
                                if (!tabButton.checked && tabButton.unseen <= 0)
                                    tabButton.unseen = status;
                            }
                        }

                        background: Rectangle {
                            color: tabButton.checked ? tabBar.raisedColor : Theme.surface
                            radius: 8
                        }

                        contentItem: RowLayout {
                            spacing: 4

                            // A spinner while a command runs, unless it's a program you work in, like python or vim.
                            Shape {
                                id: spinner
                                visible: tabButton.session.busy ?? false
                                // About the size of the codicons below.
                                implicitWidth: Math.round(title.implicitHeight * 0.75)
                                implicitHeight: implicitWidth
                                preferredRendererType: Shape.CurveRenderer

                                ShapePath {
                                    strokeColor: Theme.muted
                                    strokeWidth: 1.5
                                    fillColor: "transparent"
                                    capStyle: ShapePath.RoundCap

                                    PathAngleArc {
                                        centerX: spinner.width / 2
                                        centerY: spinner.height / 2
                                        radiusX: spinner.width / 2 - 1
                                        radiusY: radiusX
                                        sweepAngle: 270
                                    }
                                }

                                RotationAnimator on rotation {
                                    from: 0
                                    to: 360
                                    duration: 1000
                                    loops: Animation.Infinite
                                    running: spinner.visible
                                }
                            }

                            // Once a command ends while you're in another tab: a check if it succeeded, or a cross.
                            Label {
                                visible: !spinner.visible && tabButton.unseen >= 0
                                // Nerd Fonts' codicons for pass and error.
                                text: tabButton.unseen === 0 ? "" : ""
                                color: tabButton.unseen === 0 ? Theme.green : Theme.red
                            }

                            Label {
                                id: title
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
                onClicked: window.newTab()
            }

            Item {
                Layout.fillWidth: true
            }
        }

        Loader {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: tabBar.count === 0
            source: window.start
            onLoaded: item.newTab.connect(window.newTab)
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: tabBar.count > 0
            currentIndex: tabBar.currentIndex

            Repeater {
                id: pages
                model: window.tabs

                delegate: DelegateChooser {
                    role: "kind"

                    DelegateChoice {
                        roleValue: "session"

                        Tab {
                            focus: StackLayout.isCurrentItem
                            windowButtons: titleBar.windowButtons
                            onOpenPage: kind => window.openPage(kind)
                        }
                    }

                    DelegateChoice {
                        roleValue: "ai"

                        AIPage {
                            focus: StackLayout.isCurrentItem
                        }
                    }

                    DelegateChoice {
                        roleValue: "settings"

                        SettingsPage {
                            focus: StackLayout.isCurrentItem
                        }
                    }

                    DelegateChoice {
                        roleValue: "keybindings"

                        KeybindingsPage {
                            focus: StackLayout.isCurrentItem
                        }
                    }
                }
            }
        }
    }

    // The keys for these are set on the Keybindings page.
    Shortcut {
        sequence: Keybindings.keys.new_tab
        onActivated: window.newTab()
    }

    Shortcut {
        sequence: Keybindings.keys.close_tab
        enabled: tabBar.count > 0
        onActivated: window.tabs.close(tabBar.currentIndex)
    }

    Shortcut {
        sequence: Keybindings.keys.next_tab
        enabled: tabBar.count > 0
        onActivated: tabBar.currentIndex = (tabBar.currentIndex + 1) % tabBar.count
    }

    Shortcut {
        sequence: Keybindings.keys.previous_tab
        enabled: tabBar.count > 0
        onActivated: tabBar.currentIndex = (tabBar.currentIndex + tabBar.count - 1) % tabBar.count
    }

    Shortcut {
        sequence: Keybindings.keys.move_tab_left
        onActivated: window.tabs.move(tabBar.currentIndex, tabBar.currentIndex - 1)
    }

    Shortcut {
        sequence: Keybindings.keys.move_tab_right
        onActivated: window.tabs.move(tabBar.currentIndex, tabBar.currentIndex + 1)
    }

    // Not while a program you work in, like vim or less, runs, so it gets the keys: Ctrl+F pages down in both.
    Shortcut {
        sequence: Keybindings.keys.find
        enabled: window.findable && !tabBar.currentItem.session.interactive
        onActivated: window.find()
    }

    Shortcut {
        sequence: Keybindings.keys.settings
        onActivated: window.openPage("settings")
    }

    // Only in a tab with modes, like the terminal's, and not while a command runs, so the command gets the keys.
    Shortcut {
        readonly property var session: tabBar.currentItem ? tabBar.currentItem.session : null
        sequence: Keybindings.keys.switch_mode
        enabled: !!session && !!session.toggle_mode && !session.running
        onActivated: session.toggle_mode()
    }

    // Without the system's frame, the window resizes from its own edges and corners.
    Repeater {
        model: [
            { edges: Qt.LeftEdge, cursor: Qt.SizeHorCursor },
            { edges: Qt.RightEdge, cursor: Qt.SizeHorCursor },
            { edges: Qt.TopEdge, cursor: Qt.SizeVerCursor },
            { edges: Qt.BottomEdge, cursor: Qt.SizeVerCursor },
            { edges: Qt.TopEdge | Qt.LeftEdge, cursor: Qt.SizeFDiagCursor },
            { edges: Qt.BottomEdge | Qt.RightEdge, cursor: Qt.SizeFDiagCursor },
            { edges: Qt.TopEdge | Qt.RightEdge, cursor: Qt.SizeBDiagCursor },
            { edges: Qt.BottomEdge | Qt.LeftEdge, cursor: Qt.SizeBDiagCursor }
        ]

        Item {
            id: edge
            required property var modelData
            readonly property bool leftOrRight: (modelData.edges & (Qt.LeftEdge | Qt.RightEdge)) !== 0
            readonly property bool topOrBottom: (modelData.edges & (Qt.TopEdge | Qt.BottomEdge)) !== 0
            x: modelData.edges & Qt.RightEdge ? window.width - width : 0
            y: modelData.edges & Qt.BottomEdge ? window.height - height : 0
            width: leftOrRight ? 6 : window.width
            height: topOrBottom ? 6 : window.height
            visible: window.visibility === Window.Windowed

            HoverHandler {
                cursorShape: edge.modelData.cursor
            }

            DragHandler {
                target: null
                onActiveChanged: if (active) window.startSystemResize(edge.modelData.edges)
            }
        }
    }
}
