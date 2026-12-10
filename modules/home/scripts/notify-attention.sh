#!/usr/bin/env bash
# notify-attention: hooks wired in settings.nix, one script, three modes (first argument):
#   (none)    Notification, matcher permission_prompt: Claude Code fires it ~6 s after a
#             tool-permission request nobody has answered; the flag holds .message.
#   question  PreToolUse, matcher AskUserQuestion: flags at once, with the first question's text.
#   clear     PostToolUse and UserPromptSubmit: Claude resumed, so delete the flag.
# The flag is $XDG_RUNTIME_DIR/cmode-attention-<session-id> (one line); the cmode tasks pane reads
# it, flags the tab, sends the desktop notification, and clears it too (cmode.py attention_flag).
# A hook must never block or print: this exits 0 on every path and writes nothing to stdout.

input="$(cat)"
sid="$(jq -r '.session_id // empty' <<<"$input" 2>/dev/null)"
dir="${XDG_RUNTIME_DIR:-}"

# session_id becomes part of a file name: a plain id only, nothing else
[[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]] || exit 0
[ -d "$dir" ] || exit 0

if [ "${1:-}" = clear ]; then
  rm -f "$dir/cmode-attention-$sid" 2>/dev/null
  exit 0
fi

# one line, no control characters, bounded
if [ "${1:-}" = question ]; then
  filter='(try .tool_input.questions[0].question catch null) | if type == "string" and test("\\S") then . else "question waiting" end'
else
  filter='.message // ""'
fi
msg="$(jq -r "($filter) | tostring | gsub(\"[[:cntrl:]]+\"; \" \") | .[0:200]" <<<"$input" 2>/dev/null)"

# write-then-rename so the pane never reads half a line
tmp="$dir/.cmode-attention-$sid.$$"
printf '%s\n' "$msg" >"$tmp" 2>/dev/null && mv -f "$tmp" "$dir/cmode-attention-$sid" 2>/dev/null
rm -f "$tmp" 2>/dev/null
exit 0
