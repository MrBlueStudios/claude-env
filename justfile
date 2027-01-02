# claude-env — tests. Nothing here switches a system.
#
# `test` was evaluation-only until 2026-11-20, and that is how two scripts reached `main` with a
# build failure in them: `pkgs.writeShellApplication` runs `bash -n` and `shellcheck` in its
# *check* phase, which a `nix eval` never reaches. The suite was green, and `nh os switch` on
# Léon's laptop was not. `test-shellcheck` closes that, and it is the same tool with the same
# default flags rather than a lint of our own choosing — plus one trap worth stating: the Nix
# build sandbox has no locale, so a shellcheck diagnostic whose context line holds a non-ASCII
# character (an em dash, which these scripts are full of) dies with "cannot encode character"
# and exit 2. A style warning nobody would act on therefore breaks a system build, so the
# findings have to be at zero rather than merely understood.

set shell := ["bash", "-c"]

root := justfile_directory()
# The test flakes declare claude-env as `path:../..`, but Nix resolves relative inputs against the
# store copy, so the root is passed explicitly and the lock files keep only the nixpkgs/home-manager pins.
overrides := "--no-write-lock-file --override-input claude-env path:" + root + " --override-input web-stack path:" + root + "/tests/web-stack-stub"
# Nix prints the in-memory lock changes on every run; drop that noise but keep real errors.
quiet := "2> >(grep -v -e '^• ' -e '^    ' -e 'not writing modified lock' -e 'is dirty' >&2)"

default: test

# Evaluate the home-manager module (base + blitsol) and the NixOS guard on both supported releases,
# then run the guard and helper-script tests.
test: test-25-05 test-26-05 test-shellcheck test-guard test-secret-gate test-scripts test-share-app test-native test-build

# The same suite without the two real builds: everything that runs in seconds, for the inner
# loop. `test` is what runs before a commit, because `test-fast` is exactly what was green
# while the switch was broken.
test-fast: test-25-05 test-26-05 test-shellcheck test-guard test-secret-gate test-scripts test-share-app test-native

# The ground truth the eval tests cannot reach: actually build what `nh os switch` builds, so a
# failing check phase inside any writeShellApplication is caught here instead of on a laptop.
# ~40 s per release once the store is warm, minutes on a cold one. test-shellcheck is the fast
# proxy for the same failure; this is the one that cannot be fooled.
#
# Three builds per release, because the first fix covered one of them. A base-tier friend's
# generation; the same module with *every* option on, which is the only thing that builds the
# derivations behind an off-by-default flag (claude-mode, the six opt-in MCP servers); and the
# *system* guard, whose claude-guard script is a writeShellApplication of its own. Building the
# managed-settings file is enough for the last — its `command` interpolates the guard's store
# path, so the string context makes Nix realise the script in order to write the JSON.
# The built guard then runs the guard tests with that release's own jq: its lexer relies on jq's
# regex engine, and 25.05 ships jq 1.7.1 where the inner loop has 1.8.
test-build:
    @cd {{ root }} && for d in tests/eval-25.05 tests/eval-26.05; do \
        printf '%-22s %-8s ' "$d" build; \
        (cd "$d" && nix build --no-link {{overrides}} "path:$PWD#homeConfigurations.base.activationPackage" {{quiet}}) \
          && echo "home-manager generation builds: ok" || exit 1; \
        printf '%-22s %-8s ' "$d" all-on; \
        a="$(cd "$d" && nix build --no-link --print-out-paths {{overrides}} "path:$PWD#homeConfigurations.everything.activationPackage" {{quiet}})" \
          && echo "every option on builds too: ok" || exit 1; \
        printf '%-22s %-8s ' "$d" rtk; \
        s="$(grep -o -m1 '/nix/store/[a-z0-9]*-claude-settings-base.json' "$a/activate")"; \
        want=0; [ "$d" = tests/eval-26.05 ] && want=1; \
        test "$(jq '[.hooks.PreToolUse[] | select(.matcher == "Bash")] | length' "$s")" = "$want" \
          && echo "rtk.enable adds $want Bash hook(s) here (25.05 has no rtk): ok" || exit 1; \
        printf '%-22s %-8s ' "$d" claudeai; \
        b="$(cd "$d" && nix build --no-link --print-out-paths {{overrides}} "path:$PWD#homeConfigurations.base.activationPackage" {{quiet}})"; \
        keys='[.env.ENABLE_CLAUDEAI_MCP_SERVERS, .syncClaudeAiPlugins, .syncClaudeAiSkills]'; \
        test "$(jq -c "$keys" "$s" "$(grep -o -m1 '/nix/store/[a-z0-9]*-claude-settings-base.json' "$b/activate")" | tr '\n' ' ')" = '["false",false,false] [null,null,null] ' \
          && echo "claudeAi.* = false reaches settings.json, the default writes nothing: ok" || exit 1; \
        printf '%-22s %-8s ' "$d" guard; \
        f="$(cd "$d" && nix build --no-link --print-out-paths {{overrides}} "path:$PWD#nixosConfigurations.guard.config.environment.etc.\"claude-code/managed-settings.json\".source" {{quiet}})" \
          && echo "claude-guard builds: ok" || exit 1; \
        printf '%-22s %-8s ' "$d" policy; \
        jq -e '.permissions.disableBypassPermissionsMode == "disable" and (.permissions.deny | index("Read(~/.claude/.credentials.json)") and index("Bash(gh auth token*)")) and (.permissions.ask | index("mcp__claude_ai_Gmail__send_message"))' "$f" >/dev/null \
          && echo "bypass off, credential denies and connector asks present: ok" || exit 1; \
        printf '%-22s %-8s ' "$d" guard-jq; \
        bash modules/system/claude-code/guard-test.sh "$(jq -r '.hooks.PreToolUse[0].hooks[0].command' "$f")" || exit 1; \
      done

# Every script the module wraps in writeShellApplication, checked the way its check phase does:
# `bash -n -O extglob` then `shellcheck` with no flags. Run against the source rather than the
# assembled file, so it needs no build — the assembled version only adds a shebang and `set -o`
# lines, neither of which changes a finding. A finding here is a failed `nh os switch`.
test-shellcheck:
    @cd {{ root }} && fail=0; \
      if command -v shellcheck >/dev/null; then sc="shellcheck"; else sc="nix run nixpkgs#shellcheck --"; fi; \
      for f in modules/home/scripts/*.sh modules/system/claude-code/*.sh; do \
        case "$f" in *tests.sh|*-test.sh) continue ;; esac; \
        bash -n -O extglob "$f" || { echo "bash -n: $f"; fail=1; }; \
        LC_ALL=C.UTF-8 $sc -s bash "$f" || fail=1; \
      done; \
      [ "$fail" = 0 ] && echo "shellcheck: $(ls modules/home/scripts/*.sh modules/system/claude-code/*.sh | grep -vcE 'tests\.sh|-test\.sh') packaged script(s) clean" || exit 1

test-25-05:
    @just _eval tests/eval-25.05

test-26-05:
    @just _eval tests/eval-26.05

_eval dir:
    @cd {{dir}} && for c in base blitsol; do \
        printf '%-22s %-8s ' "{{dir}}" "$c"; \
        nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.$c.activationPackage.outPath" {{quiet}} && echo; \
      done
    @# The activation snippet has to find Claude Code without activation's PATH, and the path it
    @# missed on 2026-11-21 is the one home-manager-as-a-NixOS-module actually uses. Asserted
    @# here because the lookup lives in Nix rather than in a script the unit tests can run, and
    @# because its failure mode is a warning nobody reads plus pins that never apply.
    @cd {{dir}} && printf '%-22s %-8s ' "{{dir}}" claudebin && \
      nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.base.config.home.activation.claudeSettings.data" {{quiet}} \
        | grep -q '/etc/profiles/per-user/kish/bin/claude' \
      && echo "finds claude in the per-user profile: ok"
    @cd {{dir}} && printf '%-22s %-8s ' "{{dir}}" guard && \
      nix eval --raw {{overrides}} "path:$PWD#nixosConfigurations.guard.config.environment.etc.\"claude-code/managed-settings.json\".source.outPath" {{quiet}} && echo
    @# T3 Code is opt-in, and when on, its policy defaults to Supervised with telemetry off.
    @cd {{dir}} && printf '%-22s %-8s ' "{{dir}}" t3code && \
      test "$(nix eval {{overrides}} "path:$PWD#nixosConfigurations.guard.config.environment.etc" --apply 'e: e ? "t3code/policy.json"' {{quiet}})" = false && \
      nix eval --raw {{overrides}} "path:$PWD#nixosConfigurations.t3code.config.environment.etc.\"t3code/policy.json\".text" {{quiet}} \
        | jq -e '.settings.defaultRuntimeMode.value == "approval-required" and .limits.telemetry == false' >/dev/null \
      && echo "off by default; on: Supervised, telemetry off: ok"
    @cd {{dir}} && test "$(nix eval --json {{overrides}} "path:$PWD#homeConfigurations.base.config.home.file" --apply 'f: builtins.length (builtins.filter (n: builtins.match ".claude/skills/(council)/.*" n != null) (builtins.attrNames f))' {{quiet}})" = 0 \
      && echo "{{dir}}  base has no council skill: ok"
    @# The pinned upstream socratic-tutor skill (fetchFromGitHub): the file must land under
    @# .claude/skills and come from the store, with upstream's LICENSE beside it. `nix eval`
    @# exits 0 whatever it prints, so the answer is compared rather than trusted; the LICENSE
    @# check needs the real (cheap) build of the skill, since eval cannot see inside a store path.
    @cd {{dir}} && printf '%-22s %-8s ' "{{dir}}" tutor && \
      test "$(nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.base.config.home.file" --apply 'f: let t = f.".claude/skills/socratic-tutor"; in if builtins.match "/nix/store/.*" "${t.source}" != null then "ok" else "bad"' {{quiet}})" = ok \
      && echo " socratic-tutor skill is a store path: ok"
    @cd {{dir}} && printf '%-22s %-8s ' "{{dir}}" tutorlic && \
      d="$(nix build --no-link --print-out-paths {{overrides}} "path:$PWD#homeConfigurations.base.config.home.file.\".claude/skills/socratic-tutor\".source" {{quiet}})" && \
      test -f "$d/SKILL.md" && test -f "$d/LICENSE.md" && grep -q "^disable-model-invocation: true" "$d/SKILL.md" \
      && echo " socratic-tutor has SKILL.md and LICENSE.md, manual-only: ok"
    @# The tier split, which is only visible in the resolved MCP server set: a base friend must
    @# get no company server, and the Blitsol tier must get it. Opt-in modules stay off in both.
    @cd {{dir}} && test "$(nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.base.config.claude-env.mcp.declared" --apply 's: builtins.concatStringsSep "," (builtins.attrNames s)' {{quiet}})" = "atlassian,context7,playwright" \
      && echo "{{dir}}  base tier: atlassian, context7, playwright only: ok"
    @cd {{dir}} && test "$(nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.blitsol.config.claude-env.mcp.declared" --apply 's: builtins.concatStringsSep "," (builtins.attrNames s)' {{quiet}})" = "atlassian,cloudflare,context7,playwright" \
      && echo "{{dir}}  blitsol tier: adds cloudflare: ok"
    @# `cmode sessions restore` only knows what was saved while the sessions ran: the timer must exist.
    @cd {{dir}} && test "$(nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.everything.config.systemd.user" --apply 'u: if u.timers.claude-sessions.Install.WantedBy == [ "timers.target" ] && builtins.match ".*/bin/cmode sessions save" (toString u.services.claude-sessions.Service.ExecStart) != null then "ok" else "bad"' {{quiet}})" = ok \
      && echo "{{dir}}  the open Claude sessions are saved on a timer: ok"
    @# mcp.onDemand: a listed server leaves user scope but stays in the file cmode reads.
    @cd {{dir}} && test "$(nix eval --raw {{overrides}} "path:$PWD#homeConfigurations.everything.config" --apply 'c: builtins.toJSON [ (c.claude-env.mcp.declared ? playwright) (builtins.attrNames (builtins.fromJSON (builtins.unsafeDiscardStringContext c.home.file.".claude/mcp-on-demand.json".text)).mcpServers) ]' {{quiet}})" = '[false,["playwright"]]' \
      && echo "{{dir}}  on-demand servers leave user scope and stay reachable: ok"

# The PreToolUse guard's own cases (allow / ask / deny).
test-guard:
    bash modules/system/claude-code/guard-test.sh

# The commit gate: a staged fake key is refused, allowlisted fixtures pass, a clean commit costs well under a second.
test-secret-gate:
    bash modules/system/claude-code/secret-gate-test.sh

# The firecrawl wrapper and other helper scripts.
test-scripts:
    bash modules/home/scripts/tests.sh

# The share inbox's Android share target (share-app/). Pure functions only; the page is checked on the phone.
test-share-app:
    node --test share-app/*.test.mjs

# Publish share-app/ to https://crew-share.pages.dev. Needs `nix run nixpkgs#wrangler -- login` once.
share-deploy:
    nix run nixpkgs#wrangler -- pages deploy share-app --project-name crew-share --branch main

# Send a link to the crew inbox from the laptop: `just share https://example.com "why it matters"`
[positional-arguments]
share url note="":
    gh issue create -R MrBlueStudios/crew-vault -l inbox --title "$1" --body "$(printf '%s %s\n\nvia: laptop' "$1" "${2:-}")"

# What a plugin or skill tree would bring onto this machine. Run it on a checkout *before*
# `claude plugin install` executes any of its code. Exits 1 on a blocking finding; the
# exemptions it honours are in docs/vet-exemptions.md.
vet path:
    @bash {{ root }}/modules/home/scripts/claude-vet.sh \
      --exemptions {{ root }}/docs/vet-exemptions.md {{ path }}

# Where this machine's plugins have drifted from what the repo declares: a marketplace off its
# pin, a plugin enabled but never installed (or installed and never enabled), a cache left over
# from an uninstall. Pass --remote to also ask GitHub how far behind each pin now is.
plugins-check *args:
    @bash {{ root }}/modules/home/scripts/claude-plugins-check.sh {{ args }}

# The native cmode panes (native/): unit tests of the Rust ports. Needs a C linker, which a bare
# NixOS shell lacks, so it borrows gcc unless `cc` is already on PATH.
test-native:
    @cd {{ root }}/native/cmode-tasks && if command -v cc >/dev/null; then cargo test --quiet; else nix shell nixpkgs#gcc -c cargo test --quiet; fi
