#!/bin/sh
set -eu

prefix="${PREFIX:-$HOME/.local}"
mkdir -p "$prefix/lib" "$prefix/bin" "$prefix/share/applications" "$prefix/share/icons/hicolor/scalable/apps"
rm -rf "$prefix/lib/low-orbit-terminal"
skip=$(awk '/^__ARCHIVE__$/ { print NR + 1; exit }' "$0")
tail -n +"$skip" "$0" | tar -xz -C "$prefix/lib"

app="$prefix/lib/low-orbit-terminal"
ln -sf "$app/low-orbit-terminal" "$prefix/bin/low-orbit-terminal"
sed "s|^Exec=.*|Exec=$prefix/bin/low-orbit-terminal|" "$app/assets/low-orbit-terminal.desktop" \
    > "$prefix/share/applications/low-orbit-terminal.desktop"
cp "$app/assets/icon.svg" "$prefix/share/icons/hicolor/scalable/apps/low-orbit-terminal.svg"

echo "Installed Low-Orbit Terminal to $app"
command -v zsh > /dev/null || echo "Low-Orbit Terminal needs zsh, which is not installed." >&2
exit 0
__ARCHIVE__
