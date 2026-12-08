# secret-gate: PreToolUse hook that refuses a commit which would hold a credential.
#
# Why a hook and not a git hook: the crew commits with jj, and jj never runs git hooks. Every
# commit a Claude session makes goes through the Bash tool, so this is the one place that sees
# `git commit`, `jj commit` and `jj describe` alike. Humans typing in a terminal are not covered.
#
# Kept apart from guard.sh on purpose: it is a second hook entry in guard.nix, so the two scripts
# can change independently. Reads the hook payload on stdin.
#   - no output, exit 0 -> clean, or not a commit
#   - JSON "deny"       -> gitleaks found something; the commit never runs
#   - JSON "ask"        -> the scan itself failed; a failed scan must not read as a clean one
# Tested by secret-gate-test.sh (`just test-secret-gate`). Rules: gitleaks.toml (gitleaks is MIT).
#
# What is scanned: only the lines the commit would add, never a pre-existing file.
#   git: the index; with `git add`, `commit -a` in the same command, the index after `add -A`.
#   jj : the working copy against its parent (jj snapshots every file, so `jj commit`,
#        `describe`, `new`, `squash` and `split` all seal what is in the working copy).
# Both are done in a temporary index and object store, so the repo itself is not touched.
#
# shortcut: `jj git push`, `git push` and commits made with `jj describe -r <older change>` are
# not scanned, and neither is a repo reached through a shell variable, nor a file git cannot index
# (a nested repo without a commit); upgrade when one shows up.

input="$(cat)"
[ "$(jq -r '.tool_name // ""' <<<"$input")" = "Bash" ] || exit 0
cmd="$(jq -r '.tool_input.command // ""' <<<"$input")"
cwd="$(jq -r '.cwd // ""' <<<"$input")"
home="${HOME:-/nonexistent}"
has() { grep -qP -- "$1" <<<"$cmd"; }

# A simple command that starts with git/jj (after VAR=val words and global flags) and names a commit-making subcommand.
head='(?:^|[;&|(\n])\s*(?:\w+=\S*\s+)*'
flags='(?:\s+(?:-[CR]\s+\S+|--repository[= ]\S+|-c\s+\S+|--?[\w-]+(?:=\S+)?))*'
if has "${head}git${flags}\\s+commit\\b"; then vcs=git
elif has "${head}jj${flags}\\s+(commit|ci|describe|desc|new|squash|split)\\b"; then vcs=jj
else exit 0; fi

decide() {
  jq -cn --arg d "$1" --arg r "secret-gate: $2" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: $d, permissionDecisionReason: $r}}'
  exit 0
}

# Where the command runs: the cwd, moved by the last `cd X` and then by `git -C X` / `jj -R X`.
# shellcheck disable=SC2016,SC2088  # literal ~ and $HOME in the command text, on purpose
expand() {
  local t="${1#[\"\']}"
  t="${t%[\"\']}"
  case "$t" in "~") t="$home" ;; "~/"*) t="$home/${t#\~/}" ;; '$HOME') t="$home" ;; '$HOME/'*) t="$home/${t#\$HOME/}" ;; esac
  case "$t" in /*) ;; *) t="$dir/$t" ;; esac
  printf '%s' "$t"
}
dir="$cwd"
for pat in '(?:^|[;&|(]\s*)cd\s+\K(?:"[^"]+"|'"'"'[^'"'"']+'"'"'|[^\s;&|]+)' '\b(?:git\s+-C|jj\s+(?:-R|--repository))[= ]\s*\K(?:"[^"]+"|'"'"'[^'"'"']+'"'"'|[^\s;&|]+)'; do
  t="$(grep -oP -- "$pat" <<<"$cmd" | tail -n1 || true)"
  if [ -n "$t" ]; then t="$(expand "$t")"; [ -d "$t" ] && dir="$t"; fi
done
[ -d "$dir" ] || exit 0

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
scan_failed() { decide ask "could not scan this commit for secrets ($1); look at it yourself, or say so and proceed"; }
gitleaks_bin="${SECRET_GATE_GITLEAKS:-gitleaks}"
command -v "$gitleaks_bin" >/dev/null 2>&1 || scan_failed "gitleaks not found"
unset GITLEAKS_CONFIG GITLEAKS_CONFIG_TOML GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES

# Build the "staged" state the commit would have, away from the real repo.
if root="$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)"; then
  real_index="$(git -C "$root" rev-parse --path-format=absolute --git-path index)"
  real_objects="$(git -C "$root" rev-parse --path-format=absolute --git-path objects)"
  cp "$real_index" "$tmp/index" 2>/dev/null || true
  mkdir "$tmp/objects"
  export GIT_INDEX_FILE="$tmp/index" GIT_OBJECT_DIRECTORY="$tmp/objects" GIT_ALTERNATE_OBJECT_DIRECTORIES="$real_objects"
  # `git add -A` is what jj does implicitly; for git only when the same command stages.
  if [ "$vcs" = jj ] || has '\bgit\b[^;&|]*\badd\b' || has "${head}git${flags}\\s+commit\\b[^;&|]*\\s(-[a-zA-Z]*a[a-zA-Z]*|--all)\\b"; then
    # --ignore-errors: a nested repo with no commit ("does not have a commit checked out") aborts a
    # plain `add -A`, and it exits non-zero even when it indexed everything else.
    git -C "$root" add -A --ignore-errors >/dev/null 2>&1 || true
  fi
elif root="$(cd "$dir" && jj root 2>/dev/null)"; then
  # A jj repo without a .git: stage the changed files into a throw-away git dir.
  git init -q "$tmp/git" >/dev/null 2>&1 || scan_failed "git init failed"
  export GIT_DIR="$tmp/git/.git" GIT_WORK_TREE="$root"
  names="$(cd "$root" && jj --no-pager --color never diff --name-only -r @ 2>"$tmp/jj.err")" ||
    scan_failed "jj diff failed: $(head -c 120 "$tmp/jj.err")"
  while IFS= read -r f; do
    [ -n "$f" ] && { [ -e "$root/$f" ] || [ -L "$root/$f" ]; } && git add -f -- "$f" >/dev/null 2>&1
  done <<<"$names"
else
  exit 0
fi

cfg=(-c "${SECRET_GATE_CONFIG:-$(dirname "${BASH_SOURCE[0]}")/gitleaks.toml}")
[ -f "$root/.gitleaks.toml" ] && cfg=() # gitleaks reads the repo's own file by itself
rc=0
"$gitleaks_bin" git --staged --no-banner --redact -f json -r "$tmp/report.json" "${cfg[@]}" "$root" >"$tmp/log" 2>&1 || rc=$?
case "$rc" in
  0) exit 0 ;;
  1) ;;
  *) scan_failed "gitleaks exit $rc: $(tail -n1 "$tmp/log" | head -c 160)" ;;
esac

# Rule, file and line only: the report is redacted, and the value is not worth repeating anyway.
list="$(jq -r '[.[] | "\(.RuleID) \(.File):\(.StartLine)"] | .[:8] | join("; ")' "$tmp/report.json" 2>/dev/null || true)"
total="$(jq -r 'length' "$tmp/report.json" 2>/dev/null || echo '?')"
decide deny "gitleaks found $total possible secret(s) in what this commit would hold: ${list:-see gitleaks output}. Remove the value (keep it in an untracked .env or agenix). If it is not a secret, add '# gitleaks:allow' on that line, or an allowlist entry in the repo's .gitleaks.toml (extend /etc/claude-code/gitleaks.toml); do not work around this hook."
