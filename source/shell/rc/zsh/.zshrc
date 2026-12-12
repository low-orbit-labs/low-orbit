# On another machine, /ssh wrote the integration to a folder for this shell alone. Delete the folder now that it's
# read, and name the machine in each end mark (as OSC 133's aid), so the app knows where zsh is.
if [[ -n $LOW_ORBIT_REMOTE ]]; then
  rm -rf -- $LOW_ORBIT_REMOTE
  _low_orbit_aid=";aid=$USERNAME@$HOST"
  unset LOW_ORBIT_REMOTE
fi
# Put ZDOTDIR back as the user had it, so their .zshrc and any shell they start see their own setup.
if [[ -n $LOW_ORBIT_ZDOTDIR ]]; then ZDOTDIR=$LOW_ORBIT_ZDOTDIR; else unset ZDOTDIR; fi
unset LOW_ORBIT_ZDOTDIR _low_orbit_dir
[[ -r ${ZDOTDIR:-$HOME}/.zshrc ]] && source ${ZDOTDIR:-$HOME}/.zshrc

# The app shows no prompt, and zsh's mark for output without a final newline would pad the end of every output.
unsetopt prompt_sp
# Ignore comments, as in a script. zsh doesn't for typed commands unless it's told to.
setopt interactive_comments

# Mark where each command's output starts (OSC 133 C) and where it ends, with its exit status (OSC 133 D).
# The end mark runs first among the precmd functions, so $? is still the command's status.
_low_orbit_preexec() { print -rn -- $'\e]133;C\a' }
_low_orbit_precmd() {
  local code=$?
  # Keys typed into a command that it didn't read would join the next command, so drop them. The app sends the
  # next command only after the end mark, so this can't drop it.
  while read -t 0 -k 1 -s; do :; done
  # The harness runs each command in a zsh of its own. Save what's exported, with the folder as PWD, for the next zsh
  # to start from. Save it before the end mark, which tells the harness it can end this zsh.
  [[ -n $LOW_ORBIT_STATE ]] && env -0 >| $LOW_ORBIT_STATE 2>/dev/null
  print -rn -- $'\e]133;D;'$code$_low_orbit_aid$'\a'
}
preexec_functions+=(_low_orbit_preexec)

# The app's own commands, like the one /ssh runs, start with a space. Keep those out of the history.
_low_orbit_history() { [[ $1 != ' '* ]] }
zshaddhistory_functions+=(_low_orbit_history)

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

# The terminal's hidden zsh for tab completion loads its script here, once the user's own startup files have run.
if [[ -n $LOW_ORBIT_COMPLETION ]]; then
  _low_orbit_completion=$LOW_ORBIT_COMPLETION
  unset LOW_ORBIT_COMPLETION
  source $_low_orbit_completion
  unset _low_orbit_completion
fi
