# Turns a hidden zsh into one that reports how it would complete a command line, for the app's tab completion.
# It's sourced after the user's own startup files, so their completion settings apply.
#
# A request is pasted as lines: its number, the directory, a match to pick or nothing, then the command line up to the
# cursor. The answer is printed between \x02 and \x03: the number, the line before and after the cursor once zsh has
# completed it, then each match with its description. \x1f separates fields and \x1e starts each match.

PROMPT= RPROMPT= PS2=
precmd_functions=() preexec_functions=()
# Nothing it does belongs in the user's history.
unset HISTFILE
setopt no_beep
(( $+functions[compdef] )) || { autoload -Uz compinit && compinit -i }
zstyle ':completion:*' insert-tab false

typeset -ga _low_orbit_matches
typeset -g _low_orbit_pick

# Completion functions offer matches through compadd: note them, then offer them as usual.
compadd() {
    # With -O, -A or -D, a function only asks what would match: pass it on.
    if [[ ${@[1,(i)(-|--)]} == *-(O|A|D)\ * ]]; then
        builtin compadd "$@"
        return
    fi
    local -a matches descriptions arguments=("$@")
    local name i
    # -d names an array of descriptions, one for each match, or gives it inline as (…).
    if (( $@[(I)-d] )); then
        name=${@[$(( ${@[(i)-d]} + 1 ))]}
        if [[ $name == \(* ]]; then
            eval "descriptions=$name"
        else
            descriptions=("${(@P)name}")
        fi
    fi
    builtin compadd -O matches -D descriptions "$@"
    (( $#matches )) || return 1
    for i in {1..$#matches}; do
        _low_orbit_matches+=("$matches[i]"$'\x1f'"$descriptions[i]")
    done
    if [[ -n $_low_orbit_pick ]]; then
        # Offer only the picked match, by ignoring the others along with what -F already ignores.
        (( $matches[(Ie)$_low_orbit_pick] )) || return 1
        local -a ignored=(${(b)${matches:#${(b)_low_orbit_pick}}})
        local end=${arguments[(i)(-|--)]}
        i=${arguments[1,end-1][(i)-F]}
        if (( i < end - 1 )); then
            name=${arguments[i+1]}
            ignored+=("${(@P)name}")
            arguments[i+1]=ignored
        else
            arguments=(-F ignored "${arguments[@]}")
        fi
    fi
    builtin compadd "${arguments[@]}"
}

# Runs after completion: list nothing and start no menu, since either would wait for keys.
_low_orbit_quiet() {
    compstate[list]=
    [[ $compstate[insert] == *menu* ]] && compstate[insert]=unambiguous
    unset MENUSELECT
}

_low_orbit_complete() {
    local request number directory answer match
    zle .bracketed-paste request
    number=${request%%$'\n'*}
    request=${request#*$'\n'}
    directory=${request%%$'\n'*}
    request=${request#*$'\n'}
    _low_orbit_pick=${request%%$'\n'*}
    BUFFER=${request#*$'\n'}
    CURSOR=$#BUFFER
    _low_orbit_matches=()
    cd -q -- $directory 2>/dev/null
    comppostfuncs=(_low_orbit_quiet)
    zle complete-word
    answer=$'\x02'$number$'\x1f'$LBUFFER$'\x1f'$RBUFFER
    for match in "${_low_orbit_matches[@]}"; do
        answer+=$'\x1e'$match
    done
    print -rn -- "$answer"$'\x03'
    BUFFER=
}
zle -N _low_orbit_complete
bindkey -M main $'\e[200~' _low_orbit_complete

print -rn -- $'\x02\x03'
