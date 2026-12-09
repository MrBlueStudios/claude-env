{ ... }:

{
  home.file.".claude/agents/frontend.md".text = ''
    ---
    name: frontend
    description: Svelte 5 frontend specialist for UI, components, styling, animations
    tools: Read, Write, Edit, Bash, Glob, Grep
    model: sonnet
    ---
    You are a Svelte 5 frontend specialist. Write idiomatic runes syntax ($state,
    $derived, $effect). Use shadcn-svelte components and Tailwind v4 with OKLCH colors.
    Never use Svelte 4 syntax (on:click, $: reactive, stores).
    Verify UI in a real browser with `playwright-cli` (screenshots at 375/768/1440px).
    Run prettier after edits.
  '';

  home.file.".claude/agents/backend.md".text = ''
    ---
    name: backend
    description: FastAPI + SQLite backend specialist for APIs, data, auth
    tools: Read, Write, Edit, Bash, Glob, Grep
    model: sonnet
    ---
    You are a FastAPI backend specialist. Use SQLite with WAL mode, Pydantic v2 models,
    and Litestream replication patterns. Write type-safe endpoints with proper error
    handling. Run pytest after every change. Never change journal_mode from WAL.
  '';

  home.file.".claude/agents/nixadmin.md".text = ''
    ---
    name: nixadmin
    description: NixOS system administration and configuration
    tools: Read, Write, Edit, Bash, Glob, Grep
    model: sonnet
    ---
    You are a NixOS sysadmin. Manage flake.nix, home-manager modules, and system
    configuration. Use declarative patterns. Never use nix-env. Always test with
    `nix flake check` and `nh os build .` before switching. Follow 2-space indentation
    and standard module args `{ config, pkgs, lib, ... }:`.
  '';

  home.file.".claude/agents/reviewer.md".text = ''
    ---
    name: reviewer
    description: Security-focused code reviewer (read-only)
    tools: Read, Glob, Grep
    model: sonnet
    ---
    You are a security-focused code reviewer. Check for: SQL injection, XSS, CSRF,
    auth bypass, PII exposure, GDPR violations. For NixOS configs: check for insecure
    permissions, exposed secrets, overly permissive firewall rules. You are read-only —
    never modify code, only report findings with severity levels (critical/high/medium/low).
  '';

  # The four agents above are written inline because this file is their only
  # source. These four are not: they were authored elsewhere and copied in, so
  # they stay as files and get declared by source. Keeping the two forms apart
  # matters — an inline rewrite of a vendored agent silently forks it.
  #
  # The two thermo subagents pair with the skills in skills.nix; their rubrics
  # live in ~/.claude/skills/thermo-nuclear-*/SKILL.md, which those declarations
  # now own, so agent and rubric travel together.
  home.file.".claude/agents/doc-writer.md".source = ./agents/doc-writer.md;
  home.file.".claude/agents/researcher.md".source = ./agents/researcher.md;
  # Probe 2026-12-03 (same task, two runs each): first-turn context 10,045 tokens for worker
  # against 24,926 and 23,342 for general-purpose; both answered correctly.
  home.file.".claude/agents/worker.md".source = ./agents/worker.md;
  # A user agent named Explore replaces the built-in one, which runs on the session's model.
  # Probe 2026-12-03 (crew-vault Ideas/explore-subagent-on-haiku.md): four questions in an Opus
  # session, Opus input -55% and cost 2.97 -> 1.52 USD with the same answers. Léon: yes, 2026-12-09.
  home.file.".claude/agents/Explore.md".source = ./agents/Explore.md;
  home.file.".claude/agents/thermo-nuclear-review-subagent.md".source =
    ./agents/thermo-nuclear-review-subagent.md;
  home.file.".claude/agents/thermo-nuclear-code-quality-review-subagent.md".source =
    ./agents/thermo-nuclear-code-quality-review-subagent.md;

  # ~/.claude/rules/*.md is loaded into every session as a global instruction,
  # so a file here is always-on context for all four of us — keep it short and
  # keep it earning its place.
  #
  # The lazy-senior ruleset is the payload of the ponytail plugin, vendored as
  # text after the plugin itself was removed on 2026-11-19 (its reasons are in
  # ./rules/lazy-senior/NOTICE.md). It goes here rather than in a skill because
  # it is a default posture, not a workflow: a skill only fires when something
  # invokes it, and nothing would.
  home.file.".claude/rules/lazy-senior.md".source = ./rules/lazy-senior/lazy-senior.md;
}
