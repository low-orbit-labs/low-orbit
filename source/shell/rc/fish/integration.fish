# Low-Orbit's shell integration for fish, which fish runs after the user's own config.
set -e LOW_ORBIT_INTEGRATION

# Mark where each command's output starts (OSC 133 C) and where it ends, with its exit status (OSC 133 D), then tell the
# app fish's directory, as a percent-encoded file URL (OSC 7).
set -g _low_orbit_status 0
function _low_orbit_preexec --on-event fish_preexec
    printf '\e]133;C\a'
end
function _low_orbit_postexec --on-event fish_postexec
    set -g _low_orbit_status $status
end
function _low_orbit_prompt --on-event fish_prompt
    printf '\e]133;D;%s\a' $_low_orbit_status
    set -g _low_orbit_status 0
    printf '\e]7;file://%s%s\a' $hostname (string escape --style=url -- $PWD)
end

# The terminal's hidden fish for tab completion loads its script here, once the user's own config has run.
if set -q LOW_ORBIT_COMPLETION
    set -l script $LOW_ORBIT_COMPLETION
    set -e LOW_ORBIT_COMPLETION
    source $script
end
