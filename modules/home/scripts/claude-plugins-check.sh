#!/usr/bin/env bash
# Report where this machine's plugins have drifted from what claude-env declares.
#
#   claude-plugins-check [--remote]
#
# Declared is ~/.claude/settings.json, which modules/home/settings.nix writes on every switch.
# Actual is what Claude Code has on disk: the marketplace clones under
# ~/.claude/plugins/marketplaces/ and the install records in installed_plugins.json. The two
# come apart in ways that are each worth seeing:
#
#   - a marketplace clone sitting on a different commit than the declared pin, which is what a
#     refresh does on a machine too old to honour the pin;
#   - a plugin that is enabled but was never installed, or installed and never enabled — the
#     second is how two plugins sat on this machine for weeks costing nothing and doing nothing;
#   - a marketplace or plugin cache left behind by an uninstall.
#
# --remote also asks GitHub where each marketplace's default branch is now, so a pin that has
# fallen behind upstream is visible before someone decides whether to raise it.
#
# Exit 0 when everything lines up, 1 when something is reported, 2 on a usage or setup problem.
set -uo pipefail

REMOTE=0
case "${1:-}" in
  --remote) REMOTE=1 ;;
  "") ;;
  *)
    echo "usage: claude-plugins-check [--remote]" >&2
    exit 2
    ;;
esac

CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="$CLAUDE_DIR/settings.json"
PLUGINS="$CLAUDE_DIR/plugins"

if [ ! -s "$SETTINGS" ]; then
  echo "claude-plugins-check: no $SETTINGS — run a switch first" >&2
  exit 2
fi
if ! jq empty "$SETTINGS" 2>/dev/null; then
  echo "claude-plugins-check: $SETTINGS is not valid JSON" >&2
  exit 2
fi

findings=0
note() {
  findings=$((findings + 1))
  printf '  ! %s\n' "$1"
}

# ── marketplaces ─────────────────────────────────────────────────────────────

echo "marketplaces"
while IFS=$'\t' read -r name repo ref; do
  [ -n "$name" ] || continue
  clone="$PLUGINS/marketplaces/$name"
  line="  $name  $repo"
  [ "$ref" = "null" ] || line="$line  pinned ${ref:0:12}"

  if [ ! -d "$clone/.git" ]; then
    echo "$line"
    note "not cloned yet: Claude Code fetches it at the next session start"
    continue
  fi

  head="$(git -C "$clone" rev-parse HEAD 2>/dev/null)"
  echo "$line  on ${head:0:12}"

  if [ "$ref" != "null" ] && [ "$ref" != "$head" ]; then
    note "$name is on ${head:0:12} but declared at ${ref:0:12}"
  fi

  if [ "$REMOTE" = 1 ] && [ -n "$repo" ]; then
    upstream="$(gh api "repos/$repo/commits?per_page=1" --jq '.[0].sha' 2>/dev/null)"
    if [ -n "$upstream" ] && [ "$upstream" != "$head" ]; then
      # The backticks are literal text in a message, not a command substitution — and the
      # disable has to be here rather than left as a warning, because `writeShellApplication`
      # runs shellcheck at build time with no locale set, so printing a diagnostic whose
      # context line contains the em dash below kills the build (see the test-shellcheck note
      # in the justfile).
      # shellcheck disable=SC2016
      printf '    upstream is at %s — raise the pin only after `just vet`\n' "${upstream:0:12}"
    fi
  fi
done < <(jq -r '(.extraKnownMarketplaces // {}) | to_entries[]
  | [.key, (.value.source.repo // .value.source.url // ""), (.value.source.ref // "null")]
  | @tsv' "$SETTINGS")

# A clone with no declaration is either a built-in marketplace or an uninstall that left its
# files behind. Both are worth naming; only the second is drift.
if [ -d "$PLUGINS/marketplaces" ]; then
  while IFS= read -r clone; do
    name="$(basename "$clone")"
    if ! jq -e --arg n "$name" '(.extraKnownMarketplaces // {}) | has($n)' "$SETTINGS" > /dev/null 2>&1; then
      printf '  %s  not declared\n' "$name"
      case "$name" in
        claude-plugins-official | claude-code-plugins | anthropic-* | agent-skills)
          printf '    built in to Claude Code, so it needs no declaration\n'
          ;;
        *) note "$name is registered on this machine but not declared in claude-env" ;;
      esac
    fi
  done < <(find "$PLUGINS/marketplaces" -mindepth 1 -maxdepth 1 -type d | sort)
fi

# ── plugins ──────────────────────────────────────────────────────────────────

echo "plugins"
installed="$PLUGINS/installed_plugins.json"
[ -s "$installed" ] || installed=/dev/null

while IFS=$'\t' read -r id enabled; do
  [ -n "$id" ] || continue
  record="$(jq -r --arg id "$id" '(.plugins[$id] // [])[0] // {} | [(.version // "?"), (.gitCommitSha // "")] | @tsv' \
    "$installed" 2>/dev/null)"
  version="$(printf '%s' "$record" | cut -f1)"
  sha="$(printf '%s' "$record" | cut -f2)"

  if [ -z "$version" ] || [ "$version" = "?" ]; then
    printf '  %s  enabled=%s  not installed\n' "$id" "$enabled"
    [ "$enabled" = "true" ] && note "$id is enabled but not installed, so none of it loads"
    continue
  fi

  if [ -n "$sha" ]; then
    printf '  %s  %s  from %s  enabled=%s\n' "$id" "$version" "${sha:0:12}" "$enabled"
  else
    printf '  %s  %s  enabled=%s\n' "$id" "$version" "$enabled"
    note "$id records no commit, so its files are not pinned by anything (its catalog entry fetches a branch)"
  fi

  # Installed and not enabled is the quiet case: it loads nothing, costs no tokens and fires no
  # hook, so it is invisible until someone reads this. Both plugins the audit removed were here.
  if [ "$enabled" != "true" ]; then
    note "$id is installed but not enabled, so it does nothing — uninstall it or declare it"
  fi
done < <(jq -rs '
  (.[0].enabledPlugins // {}) as $enabled
  | ([ $enabled | keys[] ] + ((.[1].plugins // {}) | keys) | unique)[]
  | [., (($enabled[.] // false) | tostring)] | @tsv' "$SETTINGS" "$installed")

# ── skills ───────────────────────────────────────────────────────────────────
#
# A skill the module declares arrives as a symlink into /nix/store, so the test needs no list to
# compare against. But it arrives in *two* shapes, and reading only the first is how this report
# claimed 20 machine-only skills on a machine that had 9:
#
#   - home.file.".claude/skills/X".source = ./skills/X  links the whole directory, as the four
#     vendored packs and the two web-design skills do;
#   - home.file.".claude/skills/X/SKILL.md".text = ''…''  leaves X a *real* directory holding a
#     store symlink, which is how every skill written inline in skills.nix and modes.nix lands —
#     eleven of them on the first machine that looked.
#
# So the declaration test is the symlink target of the directory or of its SKILL.md, and only
# what fails both is on this machine alone. That is fine for a scratch skill and not fine for one
# the crew depends on, and the difference is invisible until it is counted.

if [ -d "$CLAUDE_DIR/skills" ]; then
  echo "skills"
  declared=0
  personal=()
  # claude-env.skills.personal: skills someone decided are theirs alone. A missing or unreadable
  # file means none are, so everything machine-only is still reported.
  personal_json="$CLAUDE_DIR/claude-env-personal-skills.json"
  if [ ! -s "$personal_json" ] || ! jq -e type "$personal_json" > /dev/null 2>&1; then personal_json=""; fi
  is_personal() {
    [ -n "$personal_json" ] && jq -e --arg n "$1" 'has($n)' "$personal_json" > /dev/null 2>&1
  }
  loading=()
  inert=()
  elsewhere=()
  while IFS= read -r dir; do
    name="$(basename "$dir")"
    # `synced` is Claude Code's own: the skills it pulls from the claude.ai account, controlled
    # by syncClaudeAiSkills rather than by any repo.
    [ "$name" = "synced" ] && continue

    # The link to read is the directory's if it is one, otherwise its SKILL.md's. Checked with
    # -L before -f, because -f follows a link and would read a dangling one as absent.
    target=""
    if [ -L "$dir" ]; then
      target="$(readlink "$dir")"
    elif [ -L "$dir/SKILL.md" ]; then
      target="$(readlink "$dir/SKILL.md")"
    fi

    if is_personal "$name"; then
      personal+=("$name")
      continue
    fi

    if [ -n "$target" ]; then
      case "$target" in
        /nix/store/*)
          declared=$((declared + 1))
          continue
          ;;
        *)
          elsewhere+=("$name -> $target")
          continue
          ;;
      esac
    fi

    # Only a SKILL.md directly inside the directory registers a skill. A pack with its own
    # skills/ subdirectory sits one level too deep and loads nothing at all.
    if [ -f "$dir/SKILL.md" ]; then
      loading+=("$name")
    else
      inert+=("$name")
    fi
  done < <(find "$CLAUDE_DIR/skills" -mindepth 1 -maxdepth 1 \( -type d -o -type l \) | sort)

  printf '  %d declared by the module\n' "$declared"
  if [ "${#personal[@]}" -gt 0 ]; then
    printf '  %d deliberately personal: %s\n' "${#personal[@]}" "${personal[*]}"
  fi

  if [ "${#loading[@]}" -gt 0 ]; then
    note "${#loading[@]} skill(s) load on this machine and reach no other laptop: ${loading[*]}"
  fi
  if [ "${#elsewhere[@]}" -gt 0 ]; then
    note "${#elsewhere[@]} skill(s) link outside the store, so they break on any other laptop:"
    for e in "${elsewhere[@]}"; do printf '    %s\n' "$e"; done
  fi
  if [ "${#inert[@]}" -gt 0 ]; then
    note "${#inert[@]} director(ies) here have no SKILL.md of their own, so they register nothing: ${inert[*]}"
  fi
fi

# ── leftovers ────────────────────────────────────────────────────────────────

if [ -d "$PLUGINS/cache" ]; then
  while IFS= read -r dir; do
    name="$(basename "$dir")"
    if [ ! -d "$PLUGINS/marketplaces/$name" ]; then
      size="$(du -sh "$dir" 2>/dev/null | cut -f1)"
      note "$PLUGINS/cache/$name ($size) is left over from a removed marketplace"
    fi
  done < <(find "$PLUGINS/cache" -mindepth 1 -maxdepth 1 -type d | sort)
fi

if [ -d "$PLUGINS/.trash" ] && [ -n "$(find "$PLUGINS/.trash" -mindepth 1 -maxdepth 1 2>/dev/null)" ]; then
  note "$PLUGINS/.trash ($(du -sh "$PLUGINS/.trash" 2>/dev/null | cut -f1)) is Claude Code's own \
trash from uninstalls; nothing reads it"
fi

# ── what the account pushed ──────────────────────────────────────────────────
#
# ~/.claude/plugins/synced holds plugins the claude.ai account offers: first-party marketplaces
# such as knowledge-work-plugins and claude-for-legal, downloaded whether or not anyone asked.
# Every one of them loads in every session, with its skills, agents, hooks and MCP servers, unless
# settings.json says `"<name>@synced": false` or `syncClaudeAiPlugins: false`. The .meta.json field
# `installation_preference` reads "available" either way and decides nothing. So one that loads
# without being declared is a finding: nobody chose it and no `just vet` has seen it.
echo "account-synced"
synced_meta=()
if [ -d "$PLUGINS/synced" ]; then
  while IFS= read -r f; do synced_meta+=("$f"); done \
    < <(find "$PLUGINS/synced" -mindepth 2 -maxdepth 2 -name '*.meta.json' 2>/dev/null | sort)
fi
if [ "${#synced_meta[@]}" -eq 0 ]; then
  echo "  none: nothing from the claude.ai account on this machine"
else
  synced_skills="$(find "$PLUGINS/synced" -name SKILL.md 2>/dev/null | wc -l)"
  synced_size="$(du -sh "$PLUGINS/synced" 2>/dev/null | cut -f1)"
  printf '  %d plugin(s), %s skill(s), %s — offered by the account, not by any repo\n' \
    "${#synced_meta[@]}" "$synced_skills" "${synced_size:-?}"
  # The plugin's own name keys the setting; its directory can be a UUID or end in ~g2.
  undeclared="$(for f in "${synced_meta[@]}"; do
    dir="${f%.meta.json}"
    name="$(jq -r '.name // empty' "$dir/.claude-plugin/plugin.json" 2>/dev/null)"
    [ -n "$name" ] || { name="$(basename "$dir")"; name="${name%~g*}"; }
    jq -r --arg n "$name" 'select(.syncClaudeAiPlugins != false)
      | select((.enabledPlugins // {}) | has($n + "@synced") | not) | $n' "$SETTINGS"
  done | sort)"
  if [ -n "$undeclared" ]; then
    note "$(wc -l <<< "$undeclared") load in every session and nobody declared them: $(tr '\n' ' ' <<< "$undeclared")"
    echo "    switch one off with claude-env.plugins.personal.\"<name>@synced\" = false, or all with claude-env.claudeAi.plugins = false"
  else
    echo "  none loads undeclared"
  fi
fi

echo
if [ "$findings" -eq 0 ]; then
  echo "no drift: every declared plugin is installed and every marketplace is where it should be"
  exit 0
fi
printf '%d thing(s) to look at, listed above.\n' "$findings"
exit 1
