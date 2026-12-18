from PySide6.QtCore import Qt


def encode_key(key: int, modifiers: int, text: str, application: bool = False) -> str:
    Key = Qt.Key
    shift = Qt.KeyboardModifier.ShiftModifier.value
    alt = Qt.KeyboardModifier.AltModifier.value
    control = Qt.KeyboardModifier.ControlModifier.value
    cursor_keys = {
        Key.Key_Up: "A",
        Key.Key_Down: "B",
        Key.Key_Right: "C",
        Key.Key_Left: "D",
        Key.Key_Home: "H",
        Key.Key_End: "F",
    }
    function_keys = {Key.Key_F1: "P", Key.Key_F2: "Q", Key.Key_F3: "R", Key.Key_F4: "S"}
    numbered_keys = {
        Key.Key_Insert: 2,
        Key.Key_Delete: 3,
        Key.Key_PageUp: 5,
        Key.Key_PageDown: 6,
        Key.Key_F5: 15,
        Key.Key_F6: 17,
        Key.Key_F7: 18,
        Key.Key_F8: 19,
        Key.Key_F9: 20,
        Key.Key_F10: 21,
        Key.Key_F11: 23,
        Key.Key_F12: 24,
    }
    plain_keys = {
        Key.Key_Return: "\r",
        Key.Key_Enter: "\r",
        Key.Key_Backspace: "\x7f",
        Key.Key_Tab: "\t",
        Key.Key_Backtab: "\x1b[Z",
        Key.Key_Escape: "\x1b",
    }
    control_keys = {
        Key.Key_Space: "\x00",
        Key.Key_At: "\x00",
        Key.Key_BracketLeft: "\x1b",
        Key.Key_Backslash: "\x1c",
        Key.Key_BracketRight: "\x1d",
        Key.Key_AsciiCircum: "\x1e",
        Key.Key_Underscore: "\x1f",
        Key.Key_Slash: "\x1f",
        Key.Key_Question: "\x7f",
    }

    # Modified cursor, function and numbered keys carry the modifiers as a number.
    modifier = 1 + bool(modifiers & shift) + 2 * bool(modifiers & alt) + 4 * bool(modifiers & control)
    if key in cursor_keys:
        if modifier > 1:
            return f"\x1b[1;{modifier}{cursor_keys[key]}"  # ty: ignore
        return ("\x1bO" if application else "\x1b[") + cursor_keys[key]  # ty: ignore
    if key in function_keys:
        return f"\x1b[1;{modifier}{function_keys[key]}" if modifier > 1 else "\x1bO" + function_keys[key]  # ty: ignore
    if key in numbered_keys:
        return f"\x1b[{numbered_keys[key]};{modifier}~" if modifier > 1 else f"\x1b[{numbered_keys[key]}~"  # ty: ignore

    # Alt sends Escape before the key.
    prefix = "\x1b" if modifiers & alt else ""
    if key in plain_keys:
        return prefix + plain_keys[key]  # ty: ignore
    if modifiers & control:
        if Key.Key_A <= key <= Key.Key_Z:
            return prefix + chr(key - Key.Key_A + 1)
        if key in control_keys:
            return prefix + control_keys[key]  # ty: ignore
    return prefix + text if text else ""
