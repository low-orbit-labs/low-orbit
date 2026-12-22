import QtQuick

RowListPopup {
    id: inputSpeechPicker
    onAboutToShow: AI.refresh()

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
