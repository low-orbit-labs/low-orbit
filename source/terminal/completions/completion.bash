# Turns a hidden bash into one that reports how it would complete a command line, for the app's tab completion.
# It's sourced after the user's own startup files, so their completion settings apply.
#
# A request comes on the file descriptor that LOW_ORBIT_REQUESTS names, ending with a NUL: its number, the directory, a
# match to pick or nothing, then the command line up to the cursor. The answer has the format completion.zsh describes.
#
# Readline can't be asked for its matches, so this script does what readline does: it splits the line into COMP_WORDS,
# runs the command's completion, and inserts the matches, quoting file names.

unset HISTFILE
declare -F _comp_initialize > /dev/null || declare -F _init_completion > /dev/null ||
    for _low_orbit_script in /usr/share/bash-completion/bash_completion /etc/bash_completion; do
        [[ -r $_low_orbit_script ]] && source "$_low_orbit_script" && break
    done

# compopt works only while readline completes, so this notes the options that completion functions set, like nospace.
compopt() {
    local -a arguments=("$@")
    local i
    for ((i = 0; i < $#; i += 2)); do
        [[ ${arguments[i]} == [-+]o ]] || {
            builtin compopt "$@"
            return
        }
    done
    for ((i = 0; i < $#; i += 2)); do
        _low_orbit_options=${_low_orbit_options// ${arguments[i + 1]} / }
        [[ ${arguments[i]} == -o ]] && _low_orbit_options+="${arguments[i + 1]} "
    done
    return 0
}

# bash-completion counts on compgen unquoting a file name it's given, which it does only while readline completes.
compgen() {
    local -a arguments=("$@")
    local i file=0
    for ((i = 0; i < $# - 1; i++)); do
        [[ ${arguments[i]} == -[fd] || ${arguments[i]}${arguments[i + 1]} == -A@(file|directory) ]] && file=1
        if [[ ${arguments[i]} == -- ]] && ((file)) && [[ ${arguments[i + 1]} == *[\\\'\"]* ]]; then
            _low_orbit_dequote "${arguments[i + 1]}"
            arguments[i + 1]=$REPLY
        fi
    done
    builtin compgen "${arguments[@]}"
}

_low_orbit_dequote() {
    local raw=$1 quote= c i
    REPLY=
    for ((i = 0; i < ${#raw}; i++)); do
        c=${raw:i:1}
        if [[ $quote == "'" ]]; then
            [[ $c == "'" ]] && quote= || REPLY+=$c
        elif [[ $c == '\' ]]; then
            ((i++))
            [[ $quote == '"' && ${raw:i:1} != [\"\\\$\`] ]] && REPLY+=$c
            REPLY+=${raw:i:1}
        elif [[ $quote == '"' ]]; then
            [[ $c == '"' ]] && quote= || REPLY+=$c
        elif [[ $c == [\"\'] ]]; then
            quote=$c
        else
            REPLY+=$c
        fi
    done
}

# Quotes a file name, to go inside the open quote if there is one.
_low_orbit_quote() {
    local text=$1 quote=$2
    if [[ $quote == "'" ]]; then
        REPLY=${text//\'/\'\\\'\'}
    elif [[ $quote == '"' ]]; then
        REPLY=${text//\\/\\\\}
        REPLY=${REPLY//\"/\\\"}
        REPLY=${REPLY//\$/\\\$}
        REPLY=${REPLY//\`/\\\`}
    elif [[ $text == "~"?* ]]; then
        printf -v REPLY '~%q' "${text:1}"
    elif [[ -n $text && $text != "~" ]]; then
        printf -v REPLY %q "$text"
    else
        REPLY=$text
    fi
}

_low_orbit_complete() {
    local line=$1 pick=$2 breaks=${COMP_WORDBREAKS//[\"\' $'\t\n']/}
    local quote= c i start=0 command=0 word= group=0
    # The command starts after the last separator, and the word to complete after the last break. Readline's word, which
    # completion functions get as $2, starts after an open quote, but a file name replaces the whole word.
    local readline=0
    for ((i = 0; i < ${#line}; i++)); do
        c=${line:i:1}
        if [[ $quote == "'" ]]; then
            [[ $c == "'" ]] && quote=
        elif [[ $c == '\' ]]; then
            ((i++))
        elif [[ $quote == '"' ]]; then
            [[ $c == '"' ]] && quote=
        elif [[ $c == [\"\'] ]]; then
            quote=$c
            readline=$((i + 1))
        elif [[ $c == [[:space:]] || $breaks == *"$c"* ]]; then
            start=$((i + 1))
            [[ $c == [\;\|\&\(] || $c == $'\n' ]] && command=$((i + 1))
        fi
    done
    local raw=${line:start} open=$quote current=${line:command} text=${line:start}
    [[ -n $open ]] && text=${line:readline}
    current=${current#"${current%%[![:space:]]*}"}
    # COMP_WORDS as bash makes them: split at blanks, which are dropped, and at the other breaks, which become words.
    local -a words=()
    quote=
    for ((i = 0; i < ${#current}; i++)); do
        c=${current:i:1}
        if [[ -n $quote ]]; then
            [[ $c == "$quote" ]] && quote=
            [[ $c == '\' && $quote == '"' ]] && c+=${current:i+1:1} && ((i++))
        elif [[ $c == [[:space:]] ]]; then
            [[ -n $word ]] && words+=("$word")
            word= group=0
            continue
        elif [[ $breaks == *"$c"* ]]; then
            ((group)) || { [[ -n $word ]] && words+=("$word"); }
            ((group)) || word=
            word+=$c group=1
            continue
        elif [[ $c == '\' ]]; then
            c+=${current:i+1:1}
            ((i++))
        elif [[ $c == [\"\'] ]]; then
            quote=$c
        fi
        ((group)) && words+=("$word") && word= group=0
        word+=$c
    done
    [[ -n $word || -z $current || $current == *[[:space:]] ]] && words+=("$word")

    local -a COMP_WORDS=("${words[@]}") COMPREPLY=() replies=() spec=() actions=()
    local COMP_CWORD=$((${#words[@]} - 1)) COMP_LINE=$current COMP_POINT=${#current} COMP_KEY=9 COMP_TYPE=9
    local cur name prev function program tries
    _low_orbit_options=" "
    _low_orbit_dequote "$open$raw"
    cur=$REPLY
    if ((COMP_CWORD == 0)); then
        if [[ $cur == */* ]]; then
            _low_orbit_options+="filenames "
            while IFS= read -r c; do
                [[ -d ${c/#\~\//$HOME/} || -x ${c/#\~\//$HOME/} ]] && replies+=("$c")
            done < <(builtin compgen -f -- "$cur")
        else
            mapfile -t replies < <(builtin compgen -c -- "$cur")
        fi
    else
        _low_orbit_dequote "${words[0]}"
        name=$REPLY
        prev=${words[COMP_CWORD - 1]}
        # The default completion loads the command's own, then returns 124 to have it looked up again.
        for tries in 1 2 3; do
            spec=() actions=() function= program=
            _low_orbit_options=" "
            for c in "$name" "${name##*/}"; do
                eval "spec=($(complete -p -- "$c" 2> /dev/null))"
                ((${#spec[@]})) && break
            done
            ((${#spec[@]})) || eval "spec=($(complete -p -D 2> /dev/null))"
            ((${#spec[@]})) || break
            for ((i = 1; i < ${#spec[@]} - 1; i++)); do
                case ${spec[i]} in
                    -o) _low_orbit_options+="${spec[++i]} " ;;
                    -F) function=${spec[++i]} ;;
                    -C) program=${spec[++i]} ;;
                    -[AGWXPS]) actions+=("${spec[i]}" "${spec[++i]}") ;;
                    *) actions+=("${spec[i]}") ;;
                esac
            done
            ((${#actions[@]})) && mapfile -t replies < <(builtin compgen "${actions[@]}" -- "$cur" 2> /dev/null)
            [[ -n $program ]] && mapfile -t -O ${#replies[@]} replies < <(
                export COMP_LINE COMP_POINT COMP_KEY COMP_TYPE
                eval "$program"' "$name" "$text" "$prev"' < /dev/null 2> /dev/null
            )
            if [[ -n $function ]]; then
                "$function" "$name" "$text" "$prev" < /dev/null
                (($? == 124)) && continue
                replies+=("${COMPREPLY[@]}")
            fi
            break
        done
        if ((${#replies[@]} == 0)) && [[ ${#spec[@]} == 0 || $_low_orbit_options == *" default "* ||
            $_low_orbit_options == *" bashdefault "* ]]; then
            if [[ $cur == \$* ]]; then
                mapfile -t replies < <(builtin compgen -P '$' -v -- "${cur:1}")
            elif [[ $cur == "~"* && $cur != */* ]]; then
                mapfile -t replies < <(builtin compgen -P '~' -u -- "${cur:1}")
            else
                _low_orbit_options+="filenames "
                mapfile -t replies < <(builtin compgen -f -- "$cur")
            fi
        fi
        if [[ $_low_orbit_options == *" dirnames "* ]] && ((${#replies[@]} == 0)); then
            _low_orbit_options+="filenames "
            mapfile -t replies < <(builtin compgen -d -- "$cur")
        fi
        if [[ $_low_orbit_options == *" plusdirs "* ]]; then
            _low_orbit_options+="filenames "
            mapfile -t -O ${#replies[@]} replies < <(builtin compgen -d -- "$cur")
        fi
    fi
    if ((${#replies[@]})) && [[ $_low_orbit_options != *" nosort "* ]]; then
        mapfile -t replies < <(printf '%s\n' "${replies[@]}" | sort -u)
    fi

    # Lists show a file by its name, without its folder.
    local files=0 quoted=0 match shown common
    [[ $_low_orbit_options == *" filenames "* ]] && files=1
    [[ $files == 1 && $_low_orbit_options != *" noquote "* ]] && quoted=1
    LOW_ORBIT_SHOWN=()
    for match in "${replies[@]}"; do
        shown=$match
        ((files)) && shown=${match%/} && shown=${shown##*/} || shown=${match%" "}
        [[ -n $pick && $shown == "$pick" ]] && replies=("$match") && break
        LOW_ORBIT_SHOWN+=("$shown")
    done

    REPLY=$line
    local insert= from=$start
    if ((${#replies[@]} == 1)); then
        insert=${replies[0]}
    elif ((${#replies[@]} > 1)); then
        common=${replies[0]}
        for match in "${replies[@]}"; do
            while [[ $match != "$common"* ]]; do common=${common%?}; done
        done
        ((${#common} > ${#cur})) && [[ $common == "$cur"* ]] && insert=$common
    fi
    [[ -z $insert ]] && return
    if ((quoted)); then
        _low_orbit_quote "$insert" "$open"
        REPLY=$open$REPLY
    else
        [[ -n $open ]] && from=$readline
        REPLY=$insert
    fi
    # A single match is complete: its quote closes, then a folder gets a slash and anything else a space.
    if ((${#replies[@]} == 1)); then
        REPLY+=$open
        if ((files)) && [[ -d ${insert/#\~\//$HOME/} ]]; then
            [[ $insert == */ ]] || REPLY+=/
        elif [[ $_low_orbit_options != *" nospace "* ]]; then
            REPLY+=" "
        fi
    fi
    REPLY=${line:0:from}$REPLY
}

# On Windows bash can't be passed a file descriptor, and a console redraws what it prints. So it connects to the port
# that LOW_ORBIT_PORT names, for both requests and answers. Its first answer is the token it was given.
_low_orbit_answers=1
if [[ -n $LOW_ORBIT_PORT ]]; then
    exec {LOW_ORBIT_REQUESTS}<> "/dev/tcp/127.0.0.1/$LOW_ORBIT_PORT" || exit
    _low_orbit_answers=$LOW_ORBIT_REQUESTS
fi
printf '\x02%s\x03' "$LOW_ORBIT_TOKEN" >&"$_low_orbit_answers"
unset LOW_ORBIT_PORT LOW_ORBIT_TOKEN
while IFS= read -r -d '' -u "$LOW_ORBIT_REQUESTS" _low_orbit_request; do
    _low_orbit_number=${_low_orbit_request%%$'\n'*}
    _low_orbit_request=${_low_orbit_request#*$'\n'}
    builtin cd -- "${_low_orbit_request%%$'\n'*}" > /dev/null 2>&1
    _low_orbit_request=${_low_orbit_request#*$'\n'}
    _low_orbit_complete "${_low_orbit_request#*$'\n'}" "${_low_orbit_request%%$'\n'*}"
    _low_orbit_shown=
    ((${#LOW_ORBIT_SHOWN[@]})) && printf -v _low_orbit_shown '\x1e%s\x1f' "${LOW_ORBIT_SHOWN[@]}"
    # The answer is written all at once, since a connection holds back the rest of one that comes in parts.
    printf '\x02%s\x1f%s\x1f%s\x03' "$_low_orbit_number" "$REPLY" "$_low_orbit_shown" >&"$_low_orbit_answers"
done
exit
