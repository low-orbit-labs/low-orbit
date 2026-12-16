pragma ComponentBehavior: Bound

import QtQml.Models
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    required property var tabs
    required property url logo
    required property url lightLogo
    // The app's view for when every tab is closed, which asks for a tab with its newTab signal. If the view has a
    // workspace property, it's given the window's workspace, to offer a new tab there.
    required property url start
    // The app's popups for its status bars, its other popups, like the terminal's for /ssh, and its sections of the AI
    // and Settings pages. Each is empty if the app has none.
    required property url statusPopups
    required property url popups
    required property url aiSection
    // The app's rows below the AI page's default models, like the chat's voice for reading aloud. Empty if it has none.
    required property url aiModels
    required property url settingsSection
    // What each of the app's new-tab keybindings opens, as {action: target}, like the chat's incognito tab.
    required property var tabTargets
    // The status bar popup each popup keybinding of the app toggles, as {action: popup}, like the chat's saved chats.
    required property var popupActions
    // The slot of the tab's session each session keybinding of the app calls, as {action: slot}, like the harness's
    // Send now.
    required property var sessionActions
    width: 900
    height: 600
    visible: true
    title: Qt.application.name
    flags: Qt.Window | Qt.FramelessWindowHint
    font: Fonts.font

    // When nothing has focus, like after the focused block is gone, the tab's input takes it.
    onActiveFocusItemChanged: {
        const page = pages.itemAt(tabBar.currentIndex);
        if (activeFocusItem === contentItem || activeFocusItem === page)
            page?.focusInput?.();
    }

    // Where the window works, like the harness's folder: the last current tab's location, and what a new tab there
    // opens. Only some sessions give one. It's kept once every tab is closed, so the window stays in it.
    property string location
    property url workspace

    // New tabs open right of the current one. Without a target, a new tab opens what the current tab's session gives
    // for new tabs, like the harness's folder, or the window's workspace if there's no tab.
    function addTab(target) {
        const opened = target ?? (tabBar.currentItem ? window.session?.new_tab_target : window.workspace) ?? "";
        tabBar.currentIndex = window.tabs.add(tabBar.currentIndex + 1, opened);
    }

    // For a tab the user closes, which plays a sound. A replaced tab or one whose session ended doesn't.
    function closeTab(row) {
        Sounds.play("closed");
        window.tabs.close(row);
    }

    // Opens the target in place of the tab at row, like a start page's once a folder is picked there.
    function replaceTab(row, target) {
        window.tabs.close(row);
        tabBar.currentIndex = window.tabs.add(row, target);
    }

    // Opens a page, like Settings, as a tab, or goes to it if it's open.
    function openPage(kind) {
        tabBar.currentIndex = window.tabs.open_page(kind, tabBar.currentIndex + 1);
    }

    // The current tab's session, or null with no tab or on a page, like Settings. It goes by the tab shown, since
    // TabBar doesn't say its current item changed when the first tab closes while it's current.
    readonly property var session: window.tab ? window.tab.session : null
    // Whether the window's own keys work in the tab. They don't while an interactive program, like vim or less, runs,
    // so the program gets them: Ctrl+F pages down in both.
    readonly property bool keysFree: !!session && !session.interactive
    // The session's tab that shows, or null on a page or with no tab.
    property Item tab: null

    onSessionChanged: {
        if (session && session.location) {
            window.location = session.location;
            window.workspace = session.new_tab_target;
        }
    }

    // Opens the find bar for the tab. If it's open already, selects its text to type over.
    function openFindBar() {
        window.tab.finding = true;
        findBar.takeFocus();
    }

    // Text colors are set per group, since setting them for all groups at once would override the disabled group's.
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
        mid: Theme.border
        dark: Theme.muted
        link: Theme.accent
        disabled.buttonText: Theme.muted
        disabled.text: Theme.muted
        disabled.windowText: Theme.muted
        toolTipBase: Theme.surface
        toolTipText: Theme.text
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        TitleBar {
            id: titleBar
            Layout.fillWidth: true
            logo: window.logo
            lightLogo: window.lightLogo
            findable: !!window.session
            // Only some sessions have a location, like the harness's folder. It stays once every tab is closed.
            location: tabBar.currentItem ? window.session?.location ?? "" : window.location
            onOpenPage: kind => window.openPage(kind)
            onFind: window.openFindBar()
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 0

            TabBar {
                id: tabBar
                readonly property real tabWidth: Math.min(200, (window.width - newTab.width - leftPadding - rightPadding - spacing * (count - 1)) / count)
                // The titles of the tabs not shown: dimmer than muted, so the current one stands out without a fill.
                readonly property color dimText: Qt.tint(Theme.muted, Qt.rgba(Theme.base.r, Theme.base.g, Theme.base.b, 0.25))
                topPadding: 0
                leftPadding: 4
                rightPadding: 4
                spacing: 0
                background: null
                // Closing the first tab while it's current keeps the index, but TabBar doesn't check the tab that takes its
                // place.
                onCountChanged: {
                    if (currentItem && !currentItem.checked)
                        currentItem.checked = true;
                    window.tabs.show(currentIndex);
                }
                onCurrentItemChanged: window.tabs.show(currentIndex)

                Repeater {
                    model: window.tabs

                    TabButton {
                        id: tabButton
                        required property var session
                        // "session", or a page's, like "settings".
                        required property string kind
                        required property int index
                        // The exit status of a command that ended while another tab showed, kept until this tab shows
                        // again, or -1 for none.
                        required property int unseen
                        // Whether it's the tab shown. This goes by the tab bar's index because checked can lag behind
                        // it, like when a tab closes.
                        readonly property bool current: tabBar.currentIndex === index
                        text: session.name
                        width: tabBar.tabWidth
                        verticalPadding: 4
                        horizontalPadding: 8
                        focusPolicy: Qt.NoFocus

                        // No fill, only a line between it and the tab before, and lines above and below the current tab.
                        background: Item {
                            Rectangle {
                                visible: tabButton.current
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                implicitHeight: 1
                                color: Theme.border
                            }

                            Rectangle {
                                visible: tabButton.current
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 2
                                implicitHeight: 1
                                color: Theme.border
                            }

                            Rectangle {
                                visible: tabButton.index > 0
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 2
                                implicitWidth: 1
                                color: Theme.border
                            }

                            // The last tab's line after it, before the new tab button.
                            Rectangle {
                                visible: tabButton.index === tabBar.count - 1
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 2
                                implicitWidth: 1
                                color: Theme.border
                            }
                        }

                        contentItem: RowLayout {
                            spacing: 4

                            // A dot that pulses grey while the tab is busy. Once the work ends in a tab that isn't
                            // shown, it stays until the tab is: green, red if it failed, or blue for a reply.
                            Rectangle {
                                id: dot
                                readonly property bool working: tabButton.session.busy ?? false
                                visible: working || tabButton.unseen >= 0
                                implicitWidth: Math.round(title.implicitHeight * 0.45)
                                implicitHeight: implicitWidth
                                radius: width / 2
                                color: working ? Theme.muted : tabButton.session.prose ? Theme.blue
                                    : tabButton.unseen === 0 ? Theme.green : Theme.red

                                SequentialAnimation on opacity {
                                    running: dot.working
                                    loops: Animation.Infinite
                                    onRunningChanged: if (!running) dot.opacity = 1
                                    NumberAnimation { to: 0.3; duration: 700; easing.type: Easing.InOutSine }
                                    NumberAnimation { to: 1; duration: 700; easing.type: Easing.InOutSine }
                                }
                            }

                            // The session's badges, like a pinned chat's, each {icon, style}, in the style's color.
                            Repeater {
                                model: tabButton.session.badges ?? []

                                Label {
                                    required property var modelData
                                    text: modelData.icon
                                    color: Theme[modelData.style]
                                }
                            }

                            Label {
                                id: title
                                Layout.fillWidth: true
                                text: tabButton.text
                                color: tabButton.checked || tabButton.hovered ? Theme.text : tabBar.dimText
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
                                onClicked: window.closeTab(tabButton.index)
                            }
                        }
                    }
                }
            }

            ToolButton {
                id: newTab
                // Hidden on a start page, which is a new tab already, alone or in a tab.
                visible: tabBar.count > 0 && tabBar.currentItem?.kind !== "start"
                Layout.topMargin: tabBar.topPadding
                Layout.preferredHeight: tabBar.height - tabBar.topPadding - 4
                Layout.preferredWidth: Layout.preferredHeight
                palette.buttonText: hovered ? Theme.text : Theme.muted
                text: "+"
                focusPolicy: Qt.NoFocus

                background: Rectangle {
                    color: newTab.hovered ? Theme.surface : "transparent"
                    radius: 6
                }
                onClicked: window.addTab()
            }

            Item {
                Layout.fillWidth: true
            }
        }

        Loader {
            id: startView
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: tabBar.count === 0
            source: window.start
            onLoaded: item.newTab.connect(window.addTab)

            Binding {
                target: startView.item
                property: "workspace"
                value: window.workspace
                when: !!startView.item && "workspace" in startView.item
            }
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
                            id: page
                            readonly property bool showing: StackLayout.isCurrentItem
                            focus: showing
                            findFocused: showing && findBar.focused
                            onShowingChanged: {
                                if (showing)
                                    window.tab = page;
                                else if (window.tab === page)
                                    window.tab = null;
                            }
                            Component.onCompleted: if (showing) window.tab = page
                            Component.onDestruction: if (window.tab === page) window.tab = null
                            statusPopups: window.statusPopups
                            popups: window.popups
                            onOpenPage: kind => window.openPage(kind)
                            onOpenTab: target => window.addTab(target)
                        }
                    }

                    // A new tab in an app whose tabs need a target, like the harness's folder, shows the app's start
                    // view. What's picked there replaces the tab later, so the view isn't removed while it signals.
                    DelegateChoice {
                        roleValue: "start"

                        Loader {
                            id: startPage
                            required property int index
                            focus: StackLayout.isCurrentItem
                            source: window.start
                            onLoaded: item.newTab.connect(target => Qt.callLater(window.replaceTab, startPage.index, target))
                        }
                    }

                    DelegateChoice {
                        roleValue: "ai"

                        AIPage {
                            focus: StackLayout.isCurrentItem
                            section: window.aiSection
                            models: window.aiModels
                        }
                    }

                    DelegateChoice {
                        roleValue: "settings"

                        SettingsPage {
                            focus: StackLayout.isCurrentItem
                            section: window.settingsSection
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

    // Finds text in the tab that shows, dropping from the title bar's buttons.
    FindBar {
        id: findBar
        parent: titleBar.windowButtons
        tab: window.tab
    }

    // The keys for these are set on the Keybindings page.
    Shortcut {
        sequence: Keybindings.keys.new_tab
        onActivated: window.addTab()
    }

    Instantiator {
        model: Object.keys(window.tabTargets)

        Shortcut {
            required property string modelData
            sequence: Keybindings.keys[modelData]
            onActivated: window.addTab(window.tabTargets[modelData])
        }
    }

    Instantiator {
        model: Object.keys(window.popupActions)

        Shortcut {
            required property string modelData
            sequence: Keybindings.keys[modelData]
            enabled: window.keysFree
            onActivated: window.tab.togglePopup(window.popupActions[modelData])
        }
    }

    Instantiator {
        model: Object.keys(window.sessionActions)

        Shortcut {
            required property string modelData
            sequence: Keybindings.keys[modelData]
            enabled: window.keysFree
            onActivated: window.session[window.sessionActions[modelData]]()
        }
    }

    Shortcut {
        sequence: Keybindings.keys.close_tab
        enabled: tabBar.count > 0
        onActivated: window.closeTab(tabBar.currentIndex)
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

    Shortcut {
        sequence: Keybindings.keys.find
        enabled: window.keysFree
        onActivated: window.openFindBar()
    }

    Shortcut {
        sequence: Keybindings.keys.previous_block
        enabled: window.keysFree
        onActivated: window.tab.scrollToBlock(-1)
    }

    Shortcut {
        sequence: Keybindings.keys.next_block
        enabled: window.keysFree
        onActivated: window.tab.scrollToBlock(1)
    }

    Shortcut {
        sequence: Keybindings.keys.first_block
        enabled: window.keysFree
        onActivated: window.tab.scrollToTop()
    }

    Shortcut {
        sequence: Keybindings.keys.last_block
        enabled: window.keysFree
        onActivated: window.tab.scrollToBottom()
    }

    // Zooming changes the font size setting a point at a time, within the Settings page's limits.
    Shortcut {
        sequence: Keybindings.keys.zoom_in
        onActivated: Fonts.set_size(Math.min(32, Fonts.font.pointSize + 1))
    }

    Shortcut {
        sequence: Keybindings.keys.zoom_out
        onActivated: Fonts.set_size(Math.max(6, Fonts.font.pointSize - 1))
    }

    Shortcut {
        sequence: Keybindings.keys.settings
        onActivated: window.openPage("settings")
    }

    // Only in a tab with modes, like the terminal's, and not while a command runs, so the command gets the keys.
    Shortcut {
        sequence: Keybindings.keys.switch_mode
        enabled: !!window.session && !!window.session.toggle_mode && !window.session.running
        onActivated: window.session.toggle_mode()
    }

    Shortcut {
        sequence: Keybindings.keys.voice_input
        enabled: window.keysFree
        onActivated: window.tab.toggleVoice()
    }

    // Meta-commands bound to keys, like /rename's.
    Instantiator {
        model: Keybindings.commands

        Shortcut {
            required property string modelData
            sequence: Keybindings.keys["commands." + modelData]
            enabled: window.keysFree
            onActivated: window.tab.runCommand(modelData)
        }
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
