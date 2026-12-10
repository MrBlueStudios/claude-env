#!/usr/bin/env bash
# notify-attention: hooks wired in settings.nix, one script, four modes (first argument):
#   pending   PreToolUse, every tool: records what is about to run in cmode-pending-<sid> as one
#             line "<tool_name>: <summary>", so a later permission prompt can say WHAT it is about.
#   (none)    Notification, matcher permission_prompt: Claude Code fires it ~6 s after a
#             tool-permission request nobody has answered. The flag holds the pending line (if it
#             is under 10 min old), else .message. A flag younger than 120 s is kept as it is: an
#             AskUserQuestion dialog also fires this Notification, and must not wipe the question.
#   question  PreToolUse, matcher AskUserQuestion: flags at once, with the first question's text.
#   clear     PostToolUse and UserPromptSubmit: Claude resumed, so delete the flag and pending line.
# The flag is $XDG_RUNTIME_DIR/cmode-attention-<session-id> (one line); the cmode tasks pane reads
# it, flags the tab, sends the desktop notification, and clears it too (cmode.py attention_flag).
# A hook must never block or print: this exits 0 on every path and writes nothing to stdout.

input="$(cat)"
dir="${XDG_RUNTIME_DIR:-}"

# write-then-rename so the pane never reads half a line: write_atomic <file> <line>
write_atomic() {
  local tmp="${1%/*}/.${1##*/}.$$"
  printf '%s\n' "$2" >"$tmp" 2>/dev/null && mv -f "$tmp" "$1" 2>/dev/null
  rm -f "$tmp" 2>/dev/null
}

if [ "${1:-}" = pending ]; then
  # jq prints "<sid> <line>"; sid is blanked unless it is a plain id (\z: no trailing newline)
  out="$(jq -r '
    (.session_id | if type == "string" and test("\\A[A-Za-z0-9_-]+\\z") then . else "" end) as $sid
    | ((.tool_input | objects) // {}) as $i
    | ([$i.command, $i.file_path, $i.url, $i.pattern, $i.description, (try $i.questions[0].question catch null)]
       | map(select(type == "string" and test("\\S"))) | .[0] // "") as $s
    | ((.tool_name | strings | select(test("\\S"))) // "tool" | gsub("[[:space:][:cntrl:]]+"; "_") | .[0:60]) as $t
    | "\($sid) \($t)" + (if $s == "" then "" else ": " + ($s | gsub("[[:cntrl:]]+"; " ") | .[0:160]) end)
  ' <<<"$input" 2>/dev/null)"
  sid="${out%% *}"
  [[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]] && [ -d "$dir" ] && write_atomic "$dir/cmode-pending-$sid" "${out#* }"
  exit 0
fi

sid="$(jq -r '.session_id // empty' <<<"$input" 2>/dev/null)"

# session_id becomes part of a file name: a plain id only, nothing else
[[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]] || exit 0
[ -d "$dir" ] || exit 0

if [ "${1:-}" = clear ]; then
  rm -f "$dir/cmode-attention-$sid" "$dir/cmode-pending-$sid" 2>/dev/null
  exit 0
fi

# age_of <file>: seconds since the file changed (huge when it does not exist)
age_of() {
  local m
  if m="$(stat -c %Y "$1" 2>/dev/null)"; then echo $(($(date +%s) - m)); else echo 999999999; fi
}

flag="$dir/cmode-attention-$sid"
pend="$dir/cmode-pending-$sid"

# one line, no control characters, bounded
if [ "${1:-}" = question ]; then
  filter='(try .tool_input.questions[0].question catch null) | if type == "string" and test("\\S") then . else "question waiting" end'
else
  # Notification: keep a fresh flag (a question's text), then prefer what the pending hook saw
  [ "$(age_of "$flag")" -lt 120 ] && exit 0
  filter='.message // ""'
  [ "$(age_of "$pend")" -lt 600 ] && IFS= read -r pline <"$pend" 2>/dev/null
fi
msg="${pline:-}"
[ -n "$msg" ] || msg="$(jq -r "($filter) | tostring | gsub(\"[[:cntrl:]]+\"; \" \") | .[0:200]" <<<"$input" 2>/dev/null)"

write_atomic "$flag" "$msg"
exit 0
