import QtQuick

// Picks what hears voice input: Whisper, on this computer, or a provider that's set up and has speech.
RowListPopup {
    id: inputSpeechPicker
    onAboutToShow: AI.refresh()

    // A heading for each provider, then the model it hears with.
    rows: {
        const row = (kind, text, extra) => Object.assign(
            { kind: kind, text: text, icon: "", style: "", picked: false, current: false }, extra);
        const rows = [];
        for (const provider of InputSpeech.listing) {
            rows.push(row("heading", provider.name));
            rows.push(row("item", provider.model, { picked: provider.id === InputSpeech.picked, provider: provider.id }));
        }
        return rows;
    }
    onPicked: row => {
        InputSpeech.pick(row.provider);
        inputSpeechPicker.close();
    }
}
