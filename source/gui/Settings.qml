import QtQuick
import QtQuick.Layouts

SettingsView {
    id: settings
    property url generalSettingsSection
    property url aiSettingsSection
    property url appsSettingsSection
    title: "Settings"

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: settings.generalSettingsSection
    }

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: settings.aiSettingsSection
    }

    AIProvidersSettingsSection {}

    Loader {
        Layout.fillWidth: true
        visible: item !== null
        source: settings.appsSettingsSection
    }

    AppearanceSettingsSection {}

    SoundSettingsSection {}
}
