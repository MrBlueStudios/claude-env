#!/usr/bin/env bash
# TEMPORARY: remove after we know which notification_type fires for AskUserQuestion
# Notification hook without a matcher (settings.nix): appends every payload, flattened to one
# line, to $XDG_RUNTIME_DIR/cmode-notification.log. Read it after asking Claude a question.
# Exits 0 on every path; a Notification hook cannot block.

dir="${XDG_RUNTIME_DIR:-}"
[ -d "$dir" ] || exit 0
tr '\r\n' '  ' | head -c 4000 >>"$dir/cmode-notification.log" 2>/dev/null
printf '\n' >>"$dir/cmode-notification.log" 2>/dev/null
exit 0
