#!/usr/bin/env bash
# obsidian-graph [project | cmode-graph://<percent-encoded project>]
#   (no argument)  open the vault's whole graph and bring Obsidian forward.
#   <project>      open the local graph of Projects/<project>.md: the note plus everything one link
#                  away (backlinks and forward links), coloured with the vault's own colour groups.
# Driven by Obsidian's official CLI (Settings > General > Advanced > Command line interface). No
# obsidian:// URI opens a graph view, so the project case sets the local graph's view state through
# `eval`: that is Obsidian's internal API (tested against 1.13.7) and an update can break it.
# The global graph leaf is never given options: they would be saved into .obsidian/graph.json.
# Exit 1 with one English line on stderr for a bad name, a missing note, or no usable CLI.

vault="${CMODE_VAULT:-$HOME/project-brain}"
vault="${vault%/}"

die() {
  echo "obsidian-graph: $*" >&2
  exit 1
}

# %XX -> byte. Backslashes are doubled first so printf %b cannot read them as escapes. The caller
# appends a sentinel so a trailing %0A survives the command substitution.
urldecode() {
  local s=${1//\\/\\\\}
  s=${s//%/\\x}
  printf '%b' "$s"
}

name=""
if [ $# -gt 0 ]; then
  name=$1
  if [[ $name == cmode-graph://* ]]; then
    name=${name#cmode-graph://}
    name=${name%/} # some handlers append a slash; a name cannot contain one
    [[ $name == *%00* ]] && die "invalid project name"
    name=$(
      urldecode "$name"
      printf x
    )
    name=${name%x}
  fi
  [ -n "$name" ] || die "empty project name"
  [[ $name == */* || $name == *\\* || $name == *..* || $name == *[[:cntrl:]]* ]] &&
    die "invalid project name"
  [ -f "$vault/Projects/$name.md" ] || die "no note Projects/$name.md in $vault"
fi

CLI=$(command -v obsidian-cli || command -v obsidian) ||
  die "Obsidian's CLI not found; turn on Settings > General > Advanced > Command line interface"

# cli <args...>: runs the CLI against our vault; the answer is left in OUT. Dies on anything that is
# not an answer: a timeout, "not enabled", or the CLI's own "Error: ..." / "Vault not found." lines
# (it prints those with exit 0).
cli() {
  local rc
  OUT=$(timeout 15 "$CLI" "vault=${vault##*/}" "$@" 2>&1)
  rc=$?
  [ "$rc" = 124 ] && die "Obsidian did not answer in 15 s; is it running?"
  shopt -s nocasematch
  if [[ $OUT =~ not\ enabled|disabled|command\ line\ interface ]]; then
    die "turn on Settings > General > Advanced > Command line interface in Obsidian"
  fi
  shopt -u nocasematch
  if [ "$rc" != 0 ] || [[ $OUT == Error* || $OUT == "Vault not found"* ]]; then
    die "Obsidian CLI failed: ${OUT%%$'\n'*}"
  fi
}

if [ -z "$name" ]; then
  cli command id=graph:open
else
  note="Projects/$name.md"
  json=$(jq -n --arg n "$note" '$n')
  # one local graph at a time, so repeated calls do not pile up tabs
  cli eval code="app.workspace.getLeavesOfType('localgraph').forEach(l => l.detach())"
  cli open path="$note"
  cli command id=graph:open-local
  # The colour groups are read from the vault's graph.json and put on this leaf only.
  js="(async () => { const note = $json; let l = null;"
  js+=" for (let i = 0; i < 30 && !l; i++) { l = app.workspace.getLeavesOfType('localgraph')[0]; if (!l) await new Promise(r => setTimeout(r, 100)); }"
  js+=" if (!l) return 'no local graph';"
  js+=" let groups = []; try { groups = JSON.parse(await app.vault.adapter.read('.obsidian/graph.json')).colorGroups || []; } catch (e) {}"
  js+=" const st = l.getViewState();"
  js+=" await l.setViewState({...st, state: {...st.state, file: note, options: {...st.state.options, colorGroups: groups, localJumps: 1, localBacklinks: true, localForelinks: true, 'collapse-color-groups': false}}});"
  js+=" return 'ok'; })()"
  cli eval code="$js"
  [[ $OUT == *ok* ]] || die "Obsidian opened no local graph (its internal API may have changed)"
fi

# Bring Obsidian forward; best effort, never a reason to fail.
if command -v hyprctl >/dev/null 2>&1; then
  hyprctl dispatch focuswindow 'class:md.obsidian.Obsidian' >/dev/null 2>&1
fi
exit 0
