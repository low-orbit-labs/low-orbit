import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Picks what hears voice input: one of Whisper's models, on this computer, or the model of a provider that's set up and
// has speech.
StatusPopup {
    id: picker
    onAboutToShow: AI.refresh()

    // A heading for each, then its models. Whisper's are chosen by model; a provider's by itself.
    PopupList {
        rows: {
            const row = (kind, text, extra) => Object.assign(
                { kind: kind, text: text, icon: "", style: "", chosen: false, current: false }, extra);
            const rows = [];
            for (const provider of Speech.listing) {
                rows.push(row("heading", provider.name));
                for (const model of provider.models) {
                    const id = provider.id === "whisper" ? "whisper/" + model.id : provider.id;
                    rows.push(row("item", model.name, { chosen: id === Speech.chosen, provider: provider.id, model: model.id }));
                }
            }
            return rows;
        }
        onPicked: row => {
            Speech.choose(row.provider, row.model);
            picker.close();
        }
    }
}
