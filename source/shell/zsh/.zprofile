# A login shell, like the one /ssh starts on another machine, reads .zprofile from here: read the user's own instead.
[[ -r ${LOW_ORBIT_ZDOTDIR:-$HOME}/.zprofile ]] && source ${LOW_ORBIT_ZDOTDIR:-$HOME}/.zprofile
