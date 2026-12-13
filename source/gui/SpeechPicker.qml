import QtQuick

// Picks what hears voice input: Whisper, on this computer, or a provider that's set up and has speech.
StatusPopup {
    id: picker
    onAboutToShow: AI.refresh()

    // A heading for each provider, then the model it hears with.
    rows: {
        const row = (kind, text, extra) => Object.assign(
            { kind: kind, text: text, icon: "", style: "", chosen: false, current: false }, extra);
        const rows = [];
        for (const provider of InputSpeech.listing) {
            rows.push(row("heading", provider.name));
            rows.push(row("item", provider.model, { chosen: provider.id === InputSpeech.chosen, provider: provider.id }));
        }
        return rows;
    }
    onPicked: row => {
        InputSpeech.choose(row.provider);
        picker.close();
    }
}
