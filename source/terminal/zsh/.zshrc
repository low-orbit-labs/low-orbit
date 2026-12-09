# Put ZDOTDIR back as the user had it, so their .zshrc and any shell they start see their own setup.
if [[ -n $LOW_ORBIT_ZDOTDIR ]]; then ZDOTDIR=$LOW_ORBIT_ZDOTDIR; else unset ZDOTDIR; fi
unset LOW_ORBIT_ZDOTDIR _low_orbit_dir
[[ -r ${ZDOTDIR:-$HOME}/.zshrc ]] && source ${ZDOTDIR:-$HOME}/.zshrc

# The app shows no prompt, and zsh's mark for output without a final newline would pad the end of every output.
unsetopt prompt_sp

# Mark where each command's output starts (OSC 133 C) and where it ends, with its exit status (OSC 133 D).
# The end mark goes first, so $? is still the command's status.
_low_orbit_preexec() { print -rn -- $'\e]133;C\a' }
_low_orbit_precmd() {
  local code=$?
  # Keys typed into a command that it didn't read would join the next command, so drop them. The app sends the
  # next command only after the end mark, so this can't drop it.
  while read -t 0 -k 1 -s; do :; done
  print -rn -- $'\e]133;D;'$code$'\a'
}
preexec_functions+=(_low_orbit_preexec)

# Tell the app zsh's directory before each prompt, as a percent-encoded file URL (OSC 7).
_low_orbit_directory() {
  emulate -L zsh
  local LC_ALL=C char hex encoded=
  for char in ${(s::)PWD}; do
    if [[ $char == [A-Za-z0-9/._~-] ]]; then encoded+=$char; else printf -v hex '%%%02X' "'$char"; encoded+=$hex; fi
  done
  print -rn -- $'\e]7;file://'$HOST$encoded$'\a'
}
precmd_functions=(_low_orbit_precmd _low_orbit_directory $precmd_functions)
