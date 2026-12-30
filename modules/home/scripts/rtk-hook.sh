# PreToolUse(Bash) hook: let RTK shorten a command's output (claude-env.rtk.enable).
# `rtk hook claude` answers with the command rewritten to `rtk ...`; this decides when to pass that on.
input="$(cat)"

# Outside auto mode a rewritten command asks for approval, even `ls` (measured 2026-12-30).
[ "$(jq -r '.permission_mode // empty' <<<"$input")" = auto ] || exit 0

# RTK nags once a day unless settings.json names `rtk hook claude` itself; a fresh marker mutes it.
data="${XDG_DATA_HOME:-$HOME/.local/share}/rtk"
mkdir -p "$data" && touch "$data/.hook_warn_last"

out="$(rtk hook claude <<<"$input")"
cmd="$(jq -r '.hookSpecificOutput.updatedInput.command // empty' <<<"$out")"
[ -n "$cmd" ] || exit 0

# Read(...) deny rules know `cat` or `grep`, not their rtk forms, so nothing that reads file
# contents or fetches a URL is rewritten. An allowlist, so a new RTK subcommand stays off.
allowed='git|gh(?!\s+auth)|ls|tree|cargo|pytest|vitest|jest|tsc|lint|ruff|mypy|prettier'
grep -qP "\\brtk\\s++(?!($allowed)(\\s|\$))" <<<"$cmd" && exit 0

printf '%s\n' "$out"
