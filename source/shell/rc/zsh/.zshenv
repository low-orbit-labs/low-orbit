# Low-Orbit's shell integration. zsh starts here because ZDOTDIR points here.
# Load the user's own .zshenv, then point zsh back here so it reads the .zshrc next to this file.
_low_orbit_dir=$ZDOTDIR
if [[ -n $LOW_ORBIT_ZDOTDIR ]]; then ZDOTDIR=$LOW_ORBIT_ZDOTDIR; else unset ZDOTDIR; fi
[[ -r ${ZDOTDIR:-$HOME}/.zshenv ]] && source ${ZDOTDIR:-$HOME}/.zshenv
# The user's .zshenv may move ZDOTDIR, so remember where it points.
LOW_ORBIT_ZDOTDIR=$ZDOTDIR
ZDOTDIR=$_low_orbit_dir
