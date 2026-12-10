# Layout engine for Claude Code modes.
#
# Claude Code cannot repaint its own TUI, so a "mode" is a Kitty window layout built *around* the
# live session with `kitten @` remote control (enabled in modules/home/kitty.nix). The Claude pane
# is never touched: panes are added beside it and closed again, so the session survives every
# mode switch.
#
# Modes: normal (just the chat), dashboard (panes), rapid (chat + task feed), council (agent grid),
# roblox (Studio/MCP/Rojo status + the source tree).
# Pop-out dashboard: `dash` opens ONE separate Kitty OS window (class cmode-dash) holding one tab
# per pane (tasks, todo, brain, status, artifacts, sites), on the monitor the chat is not on (Hyprland); Kitty's tab
# bar is the strip. `dock` swaps it for the slim task strip beside the chat, `undock` swaps back.
# `hud` opens the Brain HUD (one offline page from brain-graph) in its own Firefox window on the
# same other monitor; `normal` closes it again. It is independent of the Kitty windows above.
# Usage: claude-mode <mode>|dash|dock|undock|hud|status|panes

MODES="normal dashboard rapid council roblox dash dock undock hud"

DASH_CLASS="cmode-dash"
HUD_CLASS="cmode-hud"
# Firefox may ignore --class when it hands the URL to an already running instance, so the HUD is
# also recognised by its page title (<title> in brain-hud.html, shown as "BRAIN HUD — Mozilla Firefox").
HUD_TITLE="BRAIN HUD"
HUD_WS="cmode-hud" # the Hyprland workspace the fullscreen HUD lives on
# The HUD is not a Kitty window, so the state file cannot list it: its Hyprland address goes in a
# file of its own, which lets `normal` close only the window this Kitty opened.
HUD_STATE="${XDG_RUNTIME_DIR:-/tmp}/claude-mode-${KITTY_PID:-0}.hud"

# Kitty gives every window an id; ours is the one this script's shell runs in.
CLAUDE_WIN="${KITTY_WINDOW_ID:-}"
STATE_DIR="${XDG_RUNTIME_DIR:-/tmp}"
STATE="$STATE_DIR/claude-mode-${KITTY_PID:-0}.state"
# Dash panes carry the id in CMODE_SESSION_ID, so a key pressed inside the dash still knows it.
SESSION_ID="${CLAUDE_CODE_SESSION_ID:-${CMODE_SESSION_ID:-}}"

die() {
  printf 'claude-mode: %s\n' "$1" >&2
  exit 1
}

require_kitty() {
  [ -n "$CLAUDE_WIN" ] || die "not running inside Kitty (KITTY_WINDOW_ID unset — a keybinding needs \`launch --copy-env\`)"
  [ -n "${KITTY_LISTEN_ON:-}" ] || die "Kitty remote control is off (KITTY_LISTEN_ON unset)"
  kitten @ ls >/dev/null 2>&1 || die "Kitty remote control is not responding on $KITTY_LISTEN_ON"
  resolve_claude_win
}

# The id of the window in *this tab* that is actually running Claude Code, or empty.
#
# Kitty reports every window's foreground processes, and a live session shows up as argv[0]
# `claude`. Matching on the basename keeps it honest: the panes themselves run `cmode` and
# `claude-mode`, and plenty of unrelated paths contain the word "claude".
#
# Scoped to the tab holding the window the key was pressed in, so a dashboard is always built
# around the session you are looking at, never one in some other tab.
claude_win_in_my_tab() {
  kitten @ ls 2>/dev/null | jq -r --arg me "$CLAUDE_WIN" '
    [ .[].tabs[]
      | select([.windows[].id | tostring] | index($me))
      | .windows[]
      | select([ .foreground_processes[]? | (.cmdline[0] // "") | sub(".*/"; "") ]
               | index("claude"))
      | .id ] | first // empty' 2>/dev/null
}

# A mode is a view of a live session, so refuse to build one where there is no session. Without
# this the keybinding happily decorated any terminal — panes polling a session that wasn't there.
require_claude() {
  win=$(claude_win_in_my_tab)
  if [ -z "$win" ]; then
    die "no Claude Code session in this tab — a mode is a live view of one, so start \`claude\` here first"
  fi
  # Also fixes the pane-focus case: pressing the key inside a pane would otherwise split that
  # pane and nest the dashboard inside itself.
  CLAUDE_WIN="$win"
}

# From a key pressed inside the dash there is no claude in this tab: the dash panes' env names
# the chat they belong to (CMODE_CLAUDE_WIN, copied by `launch --copy-env`), so use it if it still runs claude.
require_claude_or_dash() {
  win=$(claude_win_in_my_tab)
  if [ -z "$win" ] && [ -n "${CMODE_CLAUDE_WIN:-}" ]; then
    win=$(kitten @ ls 2>/dev/null | jq -r --arg id "$CMODE_CLAUDE_WIN" '
      [ .[].tabs[].windows[] | select((.id | tostring) == $id)
        | select([ .foreground_processes[]? | (.cmdline[0] // "") | sub(".*/"; "") ] | index("claude"))
        | .id ] | first // empty' 2>/dev/null)
  fi
  [ -n "$win" ] || die "no Claude Code session in this tab (or the dash's chat has exited) — start \`claude\` here first"
  CLAUDE_WIN="$win"
}

# Lenient version for teardown and verify, which must keep working even if the session has since
# exited: prefer the real session window, else anything that is not one of our own panes.
resolve_claude_win() {
  win=$(claude_win_in_my_tab)
  if [ -n "$win" ]; then
    CLAUDE_WIN="$win"
    return 0
  fi
  if ! kitten @ ls 2>/dev/null |
    jq -e --arg id "$CLAUDE_WIN" '[.[].tabs[].windows[]
        | select((.id|tostring) == $id) | .user_vars.cmode_pane] | any' >/dev/null 2>&1; then
    return 0 # not a pane: the environment was right
  fi
  chat=$(kitten @ ls 2>/dev/null | jq -r --arg id "$CLAUDE_WIN" '
    [.[].tabs[] | select([.windows[].id | tostring] | index($id))
      | .windows[] | select(.user_vars.cmode_pane == null) | .id] | first // empty' 2>/dev/null)
  [ -n "$chat" ] && CLAUDE_WIN="$chat"
  return 0
}

# `kitten @ launch` starts the child from the *kitty server's* environment, not ours, so a bare
# `cmode` is not necessarily on its PATH (it is on ours, via this wrapper's runtimeInputs).
# Resolve it here and launch panes by absolute path.
CMODE_BIN="$(command -v cmode 2>/dev/null || true)"

require_cmode() {
  [ -n "$CMODE_BIN" ] || die "cmode is not on PATH — run \`nh os switch .\` to install the panes"
}

# --- state -------------------------------------------------------------------
# One line: "<mode> <id> <id> ...". Only panes we created are listed, so teardown can never
# close the Claude pane or a window the user opened themselves.

state_mode() {
  if [ -s "$STATE" ]; then
    cut -d' ' -f1 "$STATE"
  else
    echo normal
  fi
}

state_panes() {
  if [ -s "$STATE" ]; then
    cut -s -d' ' -f2- "$STATE"
  fi
}
state_write() {
  mode="$1"
  shift
  printf '%s %s\n' "$mode" "$*" >"$STATE"
}

# A pane id we recorded may already be gone (user closed it). Keep only ids Kitty still knows.
# jq prints one id per line, so flatten to spaces before the padded substring match below.
live_panes() {
  live=$(kitten @ ls 2>/dev/null | jq -r '.[].tabs[].windows[].id' 2>/dev/null | tr '\n' ' ')
  for id in $(state_panes); do
    case " $live " in *" $id "*) printf '%s ' "$id" ;; esac
  done
}

teardown() {
  for id in $(live_panes); do
    [ "$id" = "$CLAUDE_WIN" ] && continue # never close the session we live in
    kitten @ close-window --match "id:$id" >/dev/null 2>&1 || true
  done
  state_write normal
}

# --- layout primitives -------------------------------------------------------
# `kitten @ launch` prints the new window id. --dont-take-focus keeps the cursor in the chat.

# `--match` on launch picks the *tab*, not the window to split: kitty always splits whatever is
# focused. With --dont-take-focus the focus never moves, so without this explicit focus every
# split lands on the same pane — which is what halved the task pane twice instead of the chat.
pane() {
  location="$1"
  anchor="$2"
  label="$3"
  shift 3
  # `os-window` opens the dash window; `tab:<id>` adds a tab to the OS window holding window <id>.
  case "$location" in
    os-window) kind=(--type=os-window --os-window-class "$DASH_CLASS" --tab-title "$label") ;;
    tab:*) kind=(--type=tab --match "id:${location#tab:}" --tab-title "$label") ;;
    *) kind=(--location="$location") ;;
  esac
  case "$location" in tab:*) ;; *) kitten @ focus-window --match "id:$anchor" >/dev/null 2>&1 ;; esac
  kitten @ launch \
    "${kind[@]}" \
    --dont-take-focus \
    --cwd="${CMODE_CWD:-$PWD}" \
    --var "cmode_pane=$label" \
    --title "$label" \
    `# the kitty server's PATH is not Léon's: without this a pane cannot find roblox-doctor,` \
    `# rojo or roblox-studio, and its keys look dead` \
    --env "PATH=$PATH" \
    `# lets a pane type into the session's prompt (cmode's send_to_claude), which is what` \
    `# makes these panes usable rather than decorative` \
    --env "CMODE_CLAUDE_WIN=$CLAUDE_WIN" \
    `# the tasks pane shows only this session's task dir; the kitty server's env has no session id` \
    --env "CMODE_SESSION_ID=$SESSION_ID" \
    -- "$@" 2>/dev/null
}

# Kitty's splits layout can only put a *new* window below the one it splits, never above, so the
# chat cannot be pushed down by splitting. Instead we send the new pane to an edge and let the
# chat keep the rest. `move_to_screen_edge` acts on the focused window, hence the focus dance.
to_edge() {
  kitten @ focus-window --match "id:$1" >/dev/null 2>&1
  kitten @ action layout_action move_to_screen_edge "$2" >/dev/null 2>&1
}

# Which window sits in the given direction from the chat. Lets the layout be checked rather than
# assumed — `kitten @ ls` reports no geometry, but neighbour matching answers the same question.
neighbour_of_claude() {
  kitten @ focus-window --match "id:$CLAUDE_WIN" >/dev/null 2>&1
  kitten @ ls --match "neighbor:$1" 2>/dev/null |
    jq -r '.[].tabs[].windows[] | "\(.id):\(.title)"' 2>/dev/null | head -1
}

pane_lines() {
  kitten @ ls 2>/dev/null | jq -r ".[].tabs[].windows[]|select(.id==$1)|.lines" 2>/dev/null | head -1
}

# Léon's chosen shape: the chat is the tall pane, so the task strip is kept short. Resize by
# measurement, not by a fixed number of steps — a blind loop crushed this pane to one line,
# because how much a single increment moves depends on the split tree.
resize_toward() {
  id="$1"
  target="$2"
  step="$3"
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    have=$(pane_lines "$id")
    case "$have" in '' | *[!0-9]*) return ;; esac
    if [ "$step" -lt 0 ]; then
      [ "$have" -le "$target" ] && return
    else
      [ "$have" -ge "$target" ] && return
    fi
    kitten @ resize-window --match "id:$id" --axis vertical --increment "$step" >/dev/null 2>&1 || return
    after=$(pane_lines "$id")
    [ "$after" = "$have" ] && return # kitty refused; we are at the limit
  done
}

resize_to() { resize_toward "$1" "$2" -2; }
grow_to() { resize_toward "$1" "$2" 2; }

finish() {
  kitten @ focus-window --match "id:$CLAUDE_WIN" >/dev/null 2>&1
}

# --- pop-out dashboard (Hyprland placement) -----------------------------------
# Pure jq filters, exposed as `chat-monitor` / `monitor-ws` so tests can feed them fixture JSON.

# stdin: `hyprctl clients -j`. The monitor of the chat: the most recently focused client of our
# Kitty ($1 = KITTY_PID), ignoring the dash itself.
chat_monitor() {
  jq -r --argjson pid "$1" '[.[] | select(.pid == $pid and .class != "'"$DASH_CLASS"'")]
    | sort_by(.focusHistoryID) | (first // {}) | .monitor // empty'
}

# stdin: `hyprctl monitors -j`; $1 = the chat's monitor id. Prints the active workspace id of the
# other monitor, or nothing when there is only one (the dash then stays where it opened).
other_monitor_ws() {
  jq -r --argjson chat "$1" 'if length < 2 then empty
    else ([.[] | select(.id != $chat)] | first | .activeWorkspace.id) // empty end'
}

# Workspace to send the dash to, or empty (no hyprctl, one monitor, chat monitor unknown).
dash_target_ws() {
  command -v hyprctl >/dev/null 2>&1 || return 0
  mon=$(hyprctl clients -j 2>/dev/null | chat_monitor "${KITTY_PID:-0}")
  case "$mon" in '' | *[!0-9]*) return 0 ;; esac
  hyprctl monitors -j 2>/dev/null | other_monitor_ws "$mon"
}

# stdin: `hyprctl monitors -j`; $1 = the chat's monitor id. Prints the name of the other monitor, or
# nothing when there is only one.
other_monitor_name() {
  jq -r --argjson chat "$1" 'if length < 2 then empty
    else ([.[] | select(.id != $chat)] | first | .name) // empty end'
}

# Name of the monitor the HUD goes to, or empty (no hyprctl, one monitor, chat monitor unknown).
hud_target_monitor() {
  command -v hyprctl >/dev/null 2>&1 || return 0
  mon=$(hyprctl clients -j 2>/dev/null | chat_monitor "${KITTY_PID:-0}")
  case "$mon" in '' | *[!0-9]*) return 0 ;; esac
  hyprctl monitors -j 2>/dev/null | other_monitor_name "$mon"
}

# The HUD gets its own workspace on the other monitor and goes fullscreen there, so Firefox's bars
# are gone and the dash keeps its workspace. Focus goes back to where it was.
hud_fullscreen() {
  prev=$(hyprctl activewindow -j 2>/dev/null | jq -r '.address // empty')
  hyprctl dispatch movetoworkspacesilent "name:$HUD_WS,address:$1" >/dev/null 2>&1
  hyprctl dispatch moveworkspacetomonitor "name:$HUD_WS $2" >/dev/null 2>&1
  hyprctl dispatch focuswindow "address:$1" >/dev/null 2>&1
  hyprctl dispatch fullscreen 0 >/dev/null 2>&1
  [ -n "$prev" ] && hyprctl dispatch focuswindow "address:$prev" >/dev/null 2>&1
  return 0
}

# Hyprland addresses of windows with class $1 (and, when $2 is set, firefox windows whose title
# starts with $2), the class match first.
window_addresses() {
  hyprctl clients -j 2>/dev/null | jq -r --arg c "$1" --arg t "${2:-}" '
    [.[] | select(.class == $c or ($t != "" and .class == "firefox" and (.title | startswith($t))))]
    | sort_by(if .class == $c then 0 else 1 end) | .[].address'
}

# Wait for Hyprland to map the window (class $2, title prefix $3), send it to workspace $1 when
# there is one, and leave its address in WIN_ADDR. `--os-window-position` and Firefox's own
# placement do nothing on Wayland, so the window is moved once it exists. $4 = tries of 0.2 s.
place_window() {
  WIN_ADDR=""
  command -v hyprctl >/dev/null 2>&1 || return 0
  for _ in $(seq 1 "${4:-10}"); do
    WIN_ADDR=$(window_addresses "$2" "${3:-}" | head -1)
    [ -n "$WIN_ADDR" ] && break
    sleep 0.2
  done
  if [ -n "$WIN_ADDR" ] && [ -n "$1" ]; then
    hyprctl dispatch movetoworkspacesilent "$1,address:$WIN_ADDR" >/dev/null 2>&1
  fi
  return 0
}

# --- modes -------------------------------------------------------------------

# Close the HUD window this Kitty opened, if it is still there. The recorded address is checked
# against the live HUD windows first, so a reused address can never close somebody's browser.
hud_close() {
  [ -s "$HUD_STATE" ] || return 0
  addr=$(cat "$HUD_STATE")
  rm -f "$HUD_STATE"
  if window_addresses "$HUD_CLASS" "$HUD_TITLE" | grep -qxF "$addr"; then
    hyprctl dispatch closewindow "address:$addr" >/dev/null 2>&1
  fi
  return 0
}

mode_normal() {
  teardown
  hud_close
  kitten @ goto-layout fat >/dev/null 2>&1
  finish
  echo "mode: normal — just the chat."
}

# ┌───────────┬───────────┬───────────┐
# │ CLAUDE·   │ MY TODO   │ PROJECT·  │
# │  TASKS    │  + GUIDE  │  BRAIN    │
# ├───────────┴──┬────────┴───────────┤
# │ ▸ CLAUDE CODE│ STATUS             │
# │   (you type) │                    │
# └──────────────┴────────────────────┘
#
# Built in this order for a reason: sending the task pane to the top edge leaves the chat as a
# full-width bottom strip, and the final vsplit off the chat is what makes it bottom-*left*.
mode_dashboard() {
  teardown
  # Record the mode before the panes start: the status pane reads this file on its first frame,
  # and would otherwise label itself "normal" until its next poll.
  state_write "$MODE_NAME"
  kitten @ goto-layout splits >/dev/null 2>&1

  # 1. A sibling below the chat, then sent to the top edge; the chat keeps the whole bottom.
  tasks=$(pane hsplit "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$tasks" ] || die "could not create the task pane (is \`cmode\` on PATH?)"
  to_edge "$tasks" top

  # 2. Three across the top: tasks, then todo, with brain ending up in the right-hand corner.
  todo=$(pane vsplit "$tasks" todo "$CMODE_BIN" todo)
  brain=$(pane vsplit "$todo" brain "$CMODE_BIN" brain)

  # 3. The last split halves the chat's strip: chat bottom-left, status bottom-right.
  status=$(pane vsplit "$CLAUDE_WIN" status "$CMODE_BIN" status)

  # The chat is the tall pane. Only the chat is resized: the split tree groups panes into rows,
  # so resizing a right-column pane vertically drags the whole row boundary with it.
  grow_to "$CLAUDE_WIN" 24
  state_write dashboard "$tasks" "$brain" "$todo" "$status"
  finish
  echo "mode: dashboard — tasks, brain, todo+guide, status. /normal to collapse."
}

# One OS window, one tab per pane. Idempotent: an open dash is only focused. `undock` is the same
# call: it first tears down the docked strip (teardown closes whatever the state file lists).
mode_dash() {
  if [ "$(state_mode)" = dash ] && [ -n "$(live_panes)" ]; then
    first=$(live_panes | cut -d' ' -f1)
    kitten @ focus-window --match "id:$first" >/dev/null 2>&1
    command -v hyprctl >/dev/null 2>&1 && hyprctl dispatch focuswindow "class:$DASH_CLASS" >/dev/null 2>&1
    echo "mode: dash — already open, focused."
    return 0
  fi
  ws=$(dash_target_ws)
  teardown
  state_write dash # the status pane reads this file on its first frame
  first=$(pane os-window "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$first" ] || die "could not open the dash window (is \`cmode\` on PATH?)"
  ids="$first"
  for label in todo brain status artifacts sites; do
    id=$(pane "tab:$first" "$CLAUDE_WIN" "$label" "$CMODE_BIN" "$label")
    ids="$ids $id"
  done
  # shellcheck disable=SC2086 # ids is a space-separated list on purpose
  state_write dash $ids
  place_window "$ws" "$DASH_CLASS"
  finish
  echo "mode: dash — tasks, todo, brain, status, artifacts, sites as tabs in their own window. dock = strip beside the chat."
}

# The Brain HUD: regenerate the graph data, open the page in its own Firefox window, put it on the
# monitor the chat is not on. Idempotent: an open HUD only gets focus (the page re-reads the data
# when it becomes visible). Needs no Claude session and no Kitty, only brain-graph and a browser.
mode_hud() {
  command -v brain-graph >/dev/null 2>&1 || die "brain-graph is not on PATH — run \`nh os switch .\` to install it"
  url=$(brain-graph) || die "brain-graph failed (is the vault built? run brain-sync)"
  addr=$(window_addresses "$HUD_CLASS" "$HUD_TITLE" | head -1)
  if [ -n "$addr" ]; then
    hyprctl dispatch focuswindow "address:$addr" >/dev/null 2>&1
    printf '%s\n' "$addr" >"$HUD_STATE"
    echo "hud: already open, data refreshed, focused."
    return 0
  fi
  monname=$(hud_target_monitor)
  if command -v firefox >/dev/null 2>&1; then
    firefox --class "$HUD_CLASS" --name "$HUD_CLASS" --new-window "$url" >/dev/null 2>&1 &
  else
    xdg-open "$url" >/dev/null 2>&1 & # default browser: found by title only, no class
  fi
  disown 2>/dev/null
  place_window "" "$HUD_CLASS" "$HUD_TITLE" 40 # a cold Firefox start takes a few seconds
  [ -n "$WIN_ADDR" ] && printf '%s\n' "$WIN_ADDR" >"$HUD_STATE"
  [ -n "$WIN_ADDR" ] && [ -n "$monname" ] && hud_fullscreen "$WIN_ADDR" "$monname"
  echo "hud: opened $url"
}

# The old slim task strip beside the chat, in place of the dash window.
mode_dock() {
  teardown
  state_write dock
  kitten @ goto-layout splits >/dev/null 2>&1
  tasks=$(pane vsplit "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$tasks" ] || die "could not create the task pane (is \`cmode\` on PATH?)"
  state_write dock "$tasks"
  finish
  echo "mode: dock — chat + slim task strip. undock to pop the dash back out."
}

# Rapid-fire questions: the chat stays dominant, with only the task feed visible so Léon can see
# what the background agent is doing while answering.
mode_rapid() {
  teardown
  # Record the mode before the panes start: the status pane reads this file on its first frame,
  # and would otherwise label itself "normal" until its next poll.
  state_write "$MODE_NAME"
  kitten @ goto-layout splits >/dev/null 2>&1
  tasks=$(pane vsplit "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$tasks" ] || die "could not create the task pane (is \`cmode\` on PATH?)"
  state_write rapid "$tasks"
  finish
  echo "mode: rapid — chat + live task feed. Say 'end rapid' to stop the questions."
}

# Council: the agent roster beside the chat, with the task feed as a strip on top.
mode_council() {
  teardown
  # Record the mode before the panes start: the status pane reads this file on its first frame,
  # and would otherwise label itself "normal" until its next poll.
  state_write "$MODE_NAME"
  kitten @ goto-layout splits >/dev/null 2>&1
  tasks=$(pane hsplit "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$tasks" ] || die "could not create the task pane (is \`cmode\` on PATH?)"
  to_edge "$tasks" top
  agents=$(pane vsplit "$CLAUDE_WIN" council "$CMODE_BIN" council)
  resize_to "$tasks" 9
  state_write council "$tasks" "$agents"
  finish
  echo "mode: council — agent roster + task feed. /normal to collapse."
  # The chair writes the roster here; the COUNCIL pane renders whatever it finds.
  echo "council state: $STATE_DIR/cmode-council.json"
}

# Roblox: Studio/MCP/Rojo state and the synced source tree beside the chat, task feed on top.
#
# ┌──────────────────────────────┐
# │ CLAUDE·TASKS                 │
# ├───────────────┬──────────────┤
# │ ▸ CLAUDE CODE │ ROBLOX·      │
# │   (you type)  │   STUDIO     │
# └───────────────┴──────────────┘
#
# Same build order as council, for the same reason: the task pane goes to the top edge so the
# chat keeps the whole bottom strip, and the last vsplit makes the chat bottom-*left*.
mode_roblox() {
  teardown
  # Record the mode before the panes start: the status pane reads this file on its first frame,
  # and would otherwise label itself "normal" until its next poll.
  state_write "$MODE_NAME"
  kitten @ goto-layout splits >/dev/null 2>&1
  tasks=$(pane hsplit "$CLAUDE_WIN" tasks "$CMODE_BIN" tasks)
  [ -n "$tasks" ] || die "could not create the task pane (is \`cmode\` on PATH?)"
  to_edge "$tasks" top
  rbx=$(pane vsplit "$CLAUDE_WIN" roblox "$CMODE_BIN" roblox)
  resize_to "$tasks" 9
  state_write roblox "$tasks" "$rbx"
  finish
  echo "mode: roblox — Studio/MCP/Rojo state + the synced tree. /normal to collapse."
  echo "keys in the ROBLOX pane: o open Studio · j rojo serve · d doctor · s send path to Claude"
}

# --- entry -------------------------------------------------------------------

case "${1:-status}" in
  status)
    printf 'mode: %s\n' "$(state_mode)"
    printf 'panes: %s\n' "$(live_panes)"
    ;;
  panes) live_panes && echo ;;
  verify)
    # Report the chat's neighbours, so the layout can be checked instead of assumed.
    require_kitty
    printf 'mode: %s\n' "$(state_mode)"
    for dir in top bottom left right; do
      printf '%-7s %s\n' "$dir" "$(neighbour_of_claude "$dir")"
    done
    finish
    ;;
  normal)
    require_kitty
    mode_normal
    ;;
  dashboard | rapid | council | roblox)
    require_kitty
    require_claude
    require_cmode
    MODE_NAME="$1"
    "mode_${1}"
    ;;
  dash | undock)
    require_kitty
    require_claude_or_dash
    require_cmode
    mode_dash
    ;;
  dock)
    require_kitty
    require_claude_or_dash
    require_cmode
    mode_dock
    ;;
  hud) mode_hud ;;
  chat-monitor) chat_monitor "${2:-0}" ;; # stdin: hyprctl clients -j (tests)
  monitor-name) other_monitor_name "${2:-0}" ;; # stdin: hyprctl monitors -j (tests)
  monitor-ws) other_monitor_ws "${2:-0}" ;; # stdin: hyprctl monitors -j (tests)
  *) die "unknown mode '$1' (want one of: $MODES status panes verify)" ;;
esac
