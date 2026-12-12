# Turns a hidden fish into one that reports how it would complete a command line, for the app's tab completion.
# It's sourced after the user's own config, so their completions apply.
#
# A request comes on the file descriptor that LOW_ORBIT_REQUESTS names, ending with a NUL: its number, the directory, a
# match to pick or nothing, then the command line up to the cursor. The answer has the format completion.zsh describes.

set -g _low_orbit_requests /dev/fd/$LOW_ORBIT_REQUESTS
set -e LOW_ORBIT_REQUESTS

function _low_orbit_quote --argument-names text quote
    switch $quote
        case "'"
            string replace -a -- \\ \\\\ $text | string replace -a -- "'" "\\'"
        case '"'
            string replace -a -- \\ \\\\ $text | string replace -a -- '"' '\\"' | string replace -a -- '$' '\\$'
        case '*'
            if string match -q -- '~?*' $text
                echo -n '~'
                string escape --no-quoted -- (string sub -s 2 -- $text)
            else
                string escape --no-quoted -- $text
            end
    end
end

function _low_orbit_complete --argument-names line pick
    # The token to complete, which a match replaces: the line's last token, or an empty one after a trailing blank.
    set -l token (string match -r -- '(?:\\\\.|\'(?:\\\\.|[^\'\\\\])*\'?|"(?:\\\\.|[^"\\\\])*"?|[^\\s;|&<>()\'"\\\\])*$' $line)
    set token "$token"
    set -l before (string sub -l (math (string length -- $line) - (string length -- $token)) -- $line)
    set before "$before"
    set -l quote (string match -r -- '^[\'"]' $token)
    set quote "$quote"
    set -l cur
    if test -n "$quote"
        set cur (string sub -s 2 -- $token | string replace -r -- "$quote\$" '' | string replace -ra -- '\\\\(.)' '$1')
    else
        set cur (string unescape -- $token)
    end
    set cur "$cur"

    set -l words
    set -l shows
    set -l descriptions
    for result in (complete --do-complete=$line)
        set -l word (string split -f 1 \t -- $result)
        set -l description (string split -f 2 \t -- $result)
        # Lists show a file by its name, without its folder.
        set -l shown $word
        set -l file (string trim -r -c / -- $word)
        if string match -q -- '*/*' $file; and test -e (string replace -r -- '^~/' "$HOME/" $word)
            set shown (string replace -r -- '.*/' '' $file)
        end
        if test -n "$pick" -a "$shown" = "$pick"
            set words $word
            break
        end
        set -a words $word
        set -a shows $shown
        set -a descriptions "$description"
    end

    set -l insert
    if test (count $words) -eq 1
        set insert $words[1]
    else if test (count $words) -gt 1
        set -l common $words[1]
        for word in $words
            while test "$common" != (string sub -l (string length -- "$common") -- $word)
                set common (string sub -e -1 -- $common)
            end
        end
        set -l length (string length -- $cur)
        if test (string length -- "$common") -gt $length; and test (string sub -l $length -- $common) = "$cur"
            set insert $common
        end
    end
    set -g _low_orbit_line $line
    if test -n "$insert"
        if string match -q -- '$*' $insert
            set -g _low_orbit_line "$before$insert"
        else
            set -g _low_orbit_line "$before$quote"(_low_orbit_quote $insert "$quote")
        end
        # A single match is complete, so it gets its closing quote and a space, unless it's a folder or ends with =.
        if test (count $words) -eq 1; and not string match -q -- '*/' $insert; and not string match -q -- '*=' $insert
            set -g _low_orbit_line "$_low_orbit_line$quote "
        end
    end
    set -g _low_orbit_shows $shows
    set -g _low_orbit_descriptions $descriptions
end

printf '\x02\x03'
while true
    set -l request (head -z -n 1 < $_low_orbit_requests | string split0)
    test -n "$request"; or break
    set -l number (string split -f 1 \n -- $request)
    cd (string split -f 2 \n -- $request) 2>/dev/null
    set -l pick (string split -f 3 \n -- $request)
    set -l line (string replace -r -- '^(?:[^\n]*\n){3}' '' $request | string collect)
    _low_orbit_complete "$line" "$pick"
    printf '\x02%s\x1f%s\x1f' $number "$_low_orbit_line"
    for i in (seq (count $_low_orbit_shows))
        printf '\x1e%s\x1f%s -- %s' $_low_orbit_shows[$i] $_low_orbit_shows[$i] $_low_orbit_descriptions[$i]
    end
    printf '\x03'
end
exit
