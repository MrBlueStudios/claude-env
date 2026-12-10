#!/usr/bin/env bash
# notify-attention: Notification hook (matcher permission_prompt), wired in settings.nix.
# Claude Code fires it ~6 s after a tool-permission request nobody has answered. It writes
# $XDG_RUNTIME_DIR/cmode-attention-<session-id> (the message, one line); the cmode tasks pane
# reads that file, flags the tab and sends the desktop notification, and clears it again.
# A hook cannot block and its exit code is ignored, so this exits 0 on every path.

input="$(cat)"
sid="$(jq -r '.session_id // empty' <<<"$input" 2>/dev/null)"
dir="${XDG_RUNTIME_DIR:-}"

# session_id becomes part of a file name: a plain id only, nothing else
[[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]] || exit 0
[ -d "$dir" ] || exit 0

# one line, no control characters, bounded
msg="$(jq -r '(.message // "") | tostring | gsub("[[:cntrl:]]+"; " ") | .[0:200]' <<<"$input" 2>/dev/null)"

# write-then-rename so the pane never reads half a line
tmp="$dir/.cmode-attention-$sid.$$"
printf '%s\n' "$msg" >"$tmp" 2>/dev/null && mv -f "$tmp" "$dir/cmode-attention-$sid" 2>/dev/null
rm -f "$tmp" 2>/dev/null
exit 0
