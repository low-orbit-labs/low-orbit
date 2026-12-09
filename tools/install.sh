#!/bin/sh
set -eu

# The app's name and title, which build.py sets for the app it builds.
name=low-orbit-terminal
title="Low-Orbit Terminal"

prefix="${PREFIX:-$HOME/.local}"
mkdir -p "$prefix/lib" "$prefix/bin" "$prefix/share/applications" "$prefix/share/icons/hicolor/scalable/apps"
rm -rf "$prefix/lib/$name"
skip=$(awk '/^__ARCHIVE__$/ { print NR + 1; exit }' "$0")
tail -n +"$skip" "$0" | tar -xz -C "$prefix/lib"

app="$prefix/lib/$name"
ln -sf "$app/$name" "$prefix/bin/$name"
sed "s|^Exec=.*|Exec=$prefix/bin/$name|" "$app/assets/$name.desktop" > "$prefix/share/applications/$name.desktop"
cp "$app/assets/icon.svg" "$prefix/share/icons/hicolor/scalable/apps/$name.svg"

echo "Installed $title to $app"
[ "$name" != low-orbit-terminal ] || command -v zsh > /dev/null || echo "$title needs zsh, which is not installed." >&2
exit 0
__ARCHIVE__
