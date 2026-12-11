# Low-Orbit's shell integration for bash, which starts with it in place of ~/.bashrc.
[[ -r ~/.bashrc ]] && source ~/.bashrc

# The app sends a command of several lines as a paste, for bash to take as one.
bind 'set enable-bracketed-paste on'

# Mark where each command's output starts (OSC 133 C) and where it ends, with its exit status (OSC 133 D), then tell the
# app bash's directory, as a percent-encoded file URL (OSC 7).
PS0=$'\e]133;C\a'$PS0
_low_orbit_precmd() {
    local code=$? LC_ALL=C char encoded= i folder=$PWD
    # Keys typed into a command that it didn't read would join the next command, so drop them. The app sends the next
    # command only after the end mark, so this can't drop it.
    read -r -s -d '' -n 65536 -t 0.001 2> /dev/null
    printf '\e]133;D;%s\a' "$code"
    # Git's bash on Windows names folders its own way, like /c/Users, and the app is told Windows' way, like /C:/Users.
    if [[ -n $MSYSTEM ]]; then
        if [[ $PWD != "$_low_orbit_pwd" ]]; then
            _low_orbit_pwd=$PWD
            _low_orbit_folder=$(cygpath -m "$PWD")
            [[ $_low_orbit_folder == [A-Za-z]:* ]] && _low_orbit_folder=/$_low_orbit_folder
        fi
        folder=$_low_orbit_folder
    fi
    for ((i = 0; i < ${#folder}; i++)); do
        char=${folder:i:1}
        if [[ $char == [A-Za-z0-9/._~-] ]]; then encoded+=$char; else printf -v char '%%%02X' "'$char"; encoded+=$char; fi
    done
    printf '\e]7;file://%s%s\a' "$HOSTNAME" "$encoded"
}
PROMPT_COMMAND="_low_orbit_precmd${PROMPT_COMMAND:+;$PROMPT_COMMAND}"

# The app's own commands start with a space, and aren't kept in the history.
[[ :$HISTCONTROL: == *:ignore@(space|both):* ]] || HISTCONTROL+=${HISTCONTROL:+:}ignorespace

# The terminal's hidden bash for tab completion turns into one here, once the user's own startup files have run.
if [[ -n $LOW_ORBIT_COMPLETION ]]; then
    _low_orbit_completion=$LOW_ORBIT_COMPLETION
    unset LOW_ORBIT_COMPLETION
    source "$_low_orbit_completion"
fi
