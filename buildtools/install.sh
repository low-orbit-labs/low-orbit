#!/bin/sh
set -eu

# The app's name, command and title, which build.py sets for the app it builds.
name=low-orbit-terminal
command=lo-terminal
title="Low-Orbit Terminal"

prefix="${PREFIX:-$HOME/.local}"
mkdir -p "$prefix/lib" "$prefix/bin" "$prefix/share/applications" "$prefix/share/icons/hicolor/scalable/apps"
rm -rf "$prefix/lib/$name"
skip=$(awk '/^__ARCHIVE__$/ { print NR + 1; exit }' "$0")
tail -n +"$skip" "$0" | tar -xz -C "$prefix/lib"

app="$prefix/lib/$name"
# Until the commands got short names, the command was the app's name.
rm -f "$prefix/bin/$name"
ln -sf "$app/$command" "$prefix/bin/$command"
sed "s|^Exec=.*|Exec=$prefix/bin/$command|" "$app/assets/$name.desktop" > "$prefix/share/applications/$name.desktop"
cp "$app/assets/icon.svg" "$prefix/share/icons/hicolor/scalable/apps/$name.svg"
# A running desktop looks for new icons only when the theme's own folder changes, not the one the icon is in.
touch "$prefix/share/icons/hicolor"

echo "Installed $title to $app"
# A shell finds the app by name once its bin is on PATH. Where it isn't, every new sh or zsh adds it, and so does the
# next login: Ubuntu's own ~/.profile adds ~/.local/bin only if it was there at login, and zsh never reads ~/.profile.
case ":$PATH:" in *":$prefix/bin:"*) ;; *)
    line="case \":\$PATH:\" in *\":$prefix/bin:\"*) ;; *) export PATH=\"$prefix/bin:\$PATH\" ;; esac"
    set -- "$HOME/.profile"
    ! command -v zsh > /dev/null || set -- "$@" "${ZDOTDIR:-$HOME}/.zshenv"
    for profile; do
        grep -qxF "$line" "$profile" 2> /dev/null || {
            printf '\n%s\n' "$line" >> "$profile"
            echo "Added $prefix/bin to PATH in $profile, for new shells and your next login."
        }
    done ;;
esac
case "$name" in low-orbit-terminal | low-orbit-harness)
    command -v zsh > /dev/null || echo "$title needs zsh, which is not installed." >&2 ;;
esac
[ "$name" != low-orbit-harness ] || command -v bwrap > /dev/null ||
    echo "$title sandboxes its agent's commands with bubblewrap, which is not installed, so it asks before each one." >&2
exit 0
__ARCHIVE__
