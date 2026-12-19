# Low-Orbit's shell integration for fish, which fish runs after the user's own config.
set -e LOW_ORBIT_INTEGRATION

# Mark where each command's output starts (OSC 133 C) and where it ends, with its exit status (OSC 133 D), then tell the
# app fish's directory, as a percent-encoded file URL (OSC 7). The end mark comes as soon as the command ends: before
# each prompt, fish pads out a line with its mark for output without a final newline, which would end every output.
function _low_orbit_preexec --on-event fish_preexec
    set -g _low_orbit_generation $status_generation
    printf '\e]133;C\a'
end
function _low_orbit_postexec --on-event fish_postexec
    set -l code $status
    # A command that ran nothing, like one of only comments, leaves $status as it was, so it ends with 0.
    test $status_generation = $_low_orbit_generation; and set code 0
    printf '\e]133;D;%s\a' $code
    set -g _low_orbit_ended
end
# The first prompt and a blank command come without a command that ended, so their end mark comes with the prompt.
function _low_orbit_prompt --on-event fish_prompt
    set -q _low_orbit_ended; or printf '\e]133;D;0\a'
    set -e _low_orbit_ended
    printf '\e]7;file://%s%s\a' $hostname (string escape --style=url -- $PWD)
end

# The terminal's hidden fish for tab completion loads its script here, once the user's own config has run.
if set -q LOW_ORBIT_COMPLETION
    set -l script $LOW_ORBIT_COMPLETION
    set -e LOW_ORBIT_COMPLETION
    source $script
end
