#!/usr/bin/env bash
# Tests for secret-gate.sh. Usage: secret-gate-test.sh [path-to-gate]   (run via `just test-secret-gate`)
# Every fake credential is generated at run time, so this file holds nothing a scanner could flag.
set -uo pipefail

GATE="${1:-$(dirname "$0")/secret-gate.sh}"
SHARED="$(cd "$(dirname "$0")" && pwd)/gitleaks.toml"
export SECRET_GATE_CONFIG="$SHARED"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
export JJ_CONFIG=/dev/null JJ_USER=t JJ_EMAIL=t@t
unset GITLEAKS_CONFIG GITLEAKS_CONFIG_TOML GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
pass=0 fail=0
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

rnd() { LC_ALL=C tr -dc "$1" </dev/urandom | head -c "$2"; }
# Credential shapes gitleaks' default rules know, none of them in this file as a literal.
fake_github() { printf 'token = "ghp_%s"\n' "$(rnd 'A-Za-z0-9' 36)"; }
fake_aws() { printf 'aws_access_key_id = AKIA%s\n' "$(rnd 'A-Z2-7' 16)"; }
fake_stripe() { printf 'STRIPE = sk_live_%s\n' "$(rnd 'A-Za-z0-9' 24)"; }
fake_anthropic() { printf 'ANTHROPIC_API_KEY=sk-ant-api03-%s\n' "$(rnd 'A-Za-z0-9_-' 93)AA"; }
fake_generic() { printf 'api_key = "%s"\n' "$(rnd 'a-f0-9' 64)"; } # gitleaks:allow
# The false positives from the 2026-12-07 scan: ids, a method name, a placeholder.
fixtures() {
  printf '{"key": "einvoicing.nl-domestic-einvoicing-2030",\n "series_key": "usd_3m_interbank"}\n'
  printf '    key = "avg.betrokkenenrechten-1-maand"\n'
  printf 'Alternative keys: OnCollisionStay2D\n'
  printf -- '- Saw: alternative keys: `OnCollisionEnter2D`/`Kill` (sawing)\n'
  printf '      "seed_key": "A1_weekly_640_sr0.0_vol55",\n    - key: arc140t_vulkan_pp_tps\n'
  printf 'curl -H "Authorization: Bearer <your-token>" https://api.example.test\n'
  printf 'STRIPE_KEY=sk_test_dummy_key_0123\n'
}

gate() { # cwd command [tool]
  jq -cn --arg c "$2" --arg d "$1" --arg t "${3:-Bash}" \
    '{tool_name: $t, tool_input: {command: $c}, cwd: $d, hook_event_name: "PreToolUse"}' |
    bash -o errexit -o nounset -o pipefail "$GATE"
}
verdict() { jq -r '.hookSpecificOutput.permissionDecision // "allow"' <<<"${1:-{\}}"; }
check() { # name want got
  if [ "$2" = "$3" ]; then pass=$((pass + 1)); else fail=$((fail + 1)); printf 'FAIL %-62s want=%-5s got=%s\n' "$1" "$2" "$3"; fi
}
run() { check "$1: $3" "$2" "$(verdict "$(gate "$4" "$3")")"; } # name want command cwd

newgit() { # dir
  git init -q "$1" && printf 'hello\n' >"$1/README" && git -C "$1" add README && git -C "$1" commit -qm init
}

# ── the premise: the default rules do flag the false positives, so a pass below means something ──
fixtures >"$T/fx.txt"
n="$(gitleaks dir "$T/fx.txt" --no-banner --redact -f json -r /dev/stdout 2>/dev/null | jq length)"
check "default config flags the fixtures (premise)" yes "$([ "${n:-0}" -ge 3 ] && echo yes || echo "no:$n")"
n="$(gitleaks dir "$T/fx.txt" -c "$SHARED" --no-banner --redact -f json -r /dev/stdout 2>/dev/null | jq length)"
check "shared config flags none of them" 0 "$n"

# ── git ─────────────────────────────────────────────────────────────────────
G="$T/g"
newgit "$G"
run "clean staged file" allow 'git commit -m x' "$G"
printf 'code\n' >"$G/a.txt" && git -C "$G" add a.txt
run "clean staged file, normal commit" allow 'git commit -m "feat: add a"' "$G"

for kind in github aws stripe anthropic generic; do
  "fake_$kind" >"$G/s.txt" && git -C "$G" add s.txt
  run "staged $kind-shaped key is refused" deny 'git commit -m x' "$G"
  git -C "$G" rm -qf --cached s.txt && rm "$G/s.txt"
done

fake_github >"$G/s.txt" && git -C "$G" add s.txt
out="$(gate "$G" 'git commit -m x')"
check "refusal names the rule and the file" yes "$(jq -r '.hookSpecificOutput.permissionDecisionReason' <<<"$out" | grep -q 'github-pat.*s.txt' && echo yes || echo no)"
check "refusal never carries the value" no "$(grep -q 'ghp_' <<<"$out" && echo leak || echo no)"
run "same file, no allow comment yet" deny 'git commit -m x' "$G"
sed -i 's/$/ # gitleaks:allow/' "$G/s.txt" && git -C "$G" add s.txt
run "same file, gitleaks:allow on the line" allow 'git commit -m x' "$G"
git -C "$G" rm -qf --cached s.txt && rm "$G/s.txt"

fixtures >"$G/fx.txt" && git -C "$G" add fx.txt
run "allowlisted fixtures pass" allow 'git commit -m x' "$G"
git -C "$G" rm -qf --cached fx.txt && rm "$G/fx.txt"

# What the commit will hold depends on the command: `add -A && commit` and `commit -a` stage first.
fake_github >"$G/new.txt"
run "untracked secret, plain commit (not part of it)" allow 'git commit -m x' "$G"
run "untracked secret, add -A && commit" deny 'git add -A && git commit -m x' "$G"
run "untracked secret, add . ; commit" deny 'git add . ; git commit -m x' "$G"
rm "$G/new.txt"
printf 'v2\n' >>"$G/README" && fake_aws >>"$G/README"
run "modified tracked secret, commit -am" deny 'git commit -am x' "$G"
run "modified tracked secret, plain commit" allow 'git commit -m x' "$G"
git -C "$G" checkout -q README

fake_github >"$G/s.txt" && git -C "$G" add s.txt
run "cd elsewhere && commit" deny "cd $G && git commit -m x" "$T"
run "git -C dir commit" deny "git -C $G commit -m x" "$T"
run "env prefix" deny 'GIT_AUTHOR_NAME=x git commit -m x' "$G"
run "git status is not a commit" allow 'git status' "$G"
run "git log mentioning commit is not a commit" allow 'git log --grep commit' "$G"
run "ls" allow 'ls -la' "$G"
check "non-Bash tool" allow "$(verdict "$(gate "$G" 'git commit -m x' Read)")"
run "outside any repo" allow 'git commit -m x' "$T"
objs="$(find "$G/.git/objects" -type f | wc -l)"
gate "$G" 'git add -A && git commit -m x' >/dev/null
check "real index untouched by the scan" "A  s.txt" "$(git -C "$G" status --short | grep s.txt)"
check "no objects written into the repo by the scan" "$objs" "$(find "$G/.git/objects" -type f | wc -l)"
git -C "$G" rm -qf --cached s.txt && rm "$G/s.txt"

# a repo's own config replaces the shared one; one that extends it keeps the shared rules
R="$T/r"
newgit "$R"
printf '[extend]\nuseDefault = true\n[[allowlists]]\npaths = ["^fixtures/"]\n' >"$R/.gitleaks.toml"
mkdir "$R/fixtures" && fake_github >"$R/fixtures/k.txt" && git -C "$R" add -A
run "repo config allows its own path" allow 'git commit -m x' "$R"
fake_github >"$R/other.txt" && git -C "$R" add -A
run "repo config still refuses elsewhere" deny 'git commit -m x' "$R"
git -C "$R" reset -q && rm -r "$R/other.txt" "$R/fixtures"
printf '[extend]\npath = "%s"\n' "$SHARED" >"$R/.gitleaks.toml"
fixtures >"$R/fx.txt" && git -C "$R" add -A
run "repo config extending the shared one passes the fixtures" allow 'git commit -m x' "$R"
fake_github >"$R/other.txt" && git -C "$R" add -A
run "repo config extending the shared one still refuses keys" deny 'git commit -m x' "$R"

# a tool failure must not read as a clean scan
export SECRET_GATE_GITLEAKS=/nonexistent/gitleaks
run "gitleaks missing asks instead of passing" ask 'git commit -m x' "$R"
unset SECRET_GATE_GITLEAKS

# ── jj (does not run git hooks, which is why this gate exists) ──────────────
if command -v jj >/dev/null; then
  J="$T/j"
  mkdir "$J" && (cd "$J" && jj git init --colocate >/dev/null 2>&1)
  printf 'x\n' >"$J/ok.txt"
  run "jj colocated, clean working copy" allow 'jj commit -m x' "$J"
  fake_github >"$J/s.txt"
  for c in 'jj commit -m x' 'jj describe -m x' 'jj new' 'jj squash' 'jj split -m x' 'jj ci -m x' 'jj -R . commit -m x'; do
    run "jj colocated, secret in @" deny "$c" "$J"
  done
  run "jj log is not a commit" allow 'jj log' "$J"
  rm "$J/s.txt"

  N="$T/n"
  mkdir "$N" && (cd "$N" && jj git init --no-colocate >/dev/null 2>&1)
  check "jj-only repo has no .git (premise)" no "$([ -e "$N/.git" ] && echo yes || echo no)"
  printf 'x\n' >"$N/ok.txt"
  run "jj-only, clean" allow 'jj commit -m x' "$N"
  fake_aws >"$N/s.txt"
  run "jj-only, secret in @" deny 'jj commit -m x' "$N"
  rm "$N/s.txt" && fixtures >"$N/fx.txt"
  run "jj-only, allowlisted fixtures" allow 'jj commit -m x' "$N"
  rm "$N/fx.txt"
else
  echo "skip: jj not on PATH, 12 jj cases not run"
fi

# ── cost: a commit that holds nothing secret must not wait on the gate ──────
for i in 1 2 3; do printf 'line %s\n' "$i" >"$G/f$i.txt"; done
git -C "$G" add -A
best=99999
for _ in 1 2 3 4 5; do
  s=$(date +%s%N); gate "$G" 'git add -A && git commit -m x' >/dev/null; e=$(date +%s%N)
  ms=$(((e - s) / 1000000)); [ "$ms" -lt "$best" ] && best=$ms
done
echo "gate on a clean commit: ${best} ms (best of 5)"
check "clean commit gate under 1000 ms" yes "$([ "$best" -lt 1000 ] && echo yes || echo "no:${best}ms")"

echo "secret-gate: $pass passed, $fail failed"
[ "$fail" = 0 ]
