{ config, lib, ... }:

# ~/.claude/CLAUDE.md: the part all four of us share, then whatever the person adds.
let
  cfg = config.claude-env;
  shared = ''
    # ${cfg.user.name} — crew conventions (claude-env, tier: ${cfg.tier})

    ## Preferences
    - NixOS with home-manager; this module manages ~/.claude. Edit it in the claude-env repo, not in place.
    - Use jj for version control in colocated repos; prefer jj commands over git
    - Run `just test` before committing. Never commit failing tests
    - Conventional commits (feat/fix/chore/docs prefix)
    - Code, comments, CLI output and notifications are English. Dutch only for end-user copy on
      sites shipped to Dutch customers, and only when asked for.
    - Free tooling only: no paid APIs, credits, subscriptions or servers unless ${cfg.user.name}
      chooses the purchase. A free tier counts only if its terms allow commercial use from the EEA.
    - Everything we build on must be licensed for commercial use, so the crew can sell what it
      makes: MIT, Apache-2.0, BSD, ISC and similar are fine. Flag GPL/AGPL for anything shipped or
      hosted for customers. Non-commercial or research-only licences are out. MIT + NO CLAUDE
      (MITNC-1.0) is custom: read it, never ship it. State the licence when you recommend a tool,
      library or model.

    ## Subagents
    - A fully briefed implementation task goes to subagent_type `worker` (Sonnet, a much smaller start context), not general-purpose.
    - A prompt that names a vault field value (`status:`, `kind:`, `outcome:`) copies it from `enums` in crew-memory's `tools/crew_memory/schema.py`; `just lint` there rejects any other.

    ## Stack defaults
    - Frontend: SvelteKit 5 + Svelte 5 runes + shadcn-svelte + Tailwind v4
    - Backend: FastAPI + SQLite WAL + Pydantic v2
    - Infra: Contabo Cloud VPS + Caddy + Cloudflare + Litestream to S3
    - NixOS: flakes, home-manager, 2-space indent

    ## CLI-first
    Prefer these over MCP tools: `gh … --json --jq` (GitHub), `playwright-cli` (browser),
    `sqlite-utils`/`litecli` (SQLite), `rg`/`fd`, `jq`, `nix search`/`nix eval`, `just <recipe>`.
    Ask for compact output (`--json` + `--jq`, `-l`, `--stat`) instead of full dumps.
    Local tools: `claude-artifacts` (files Claude wrote here), `compliance-scan` (web legal red flags).

    ## Guardrails
    A managed PreToolUse guard denies destructive commands and reads of .env, /run/agenix and SSH
    keys. If it blocks something legitimate, say so and ask ${cfg.user.name} — don't work around it.

    ## Do it yourself, hand over only what you must
    If a tool in this session can do a step, do it: read-only checks, test runs, edits, commits on
    a branch, opening a PR. Script anything interactive instead of walking ${cfg.user.name} through it.
    Hand over only what needs a password, sudo or a login you lack, or what the guard blocks.
    Anything hard to undo or outward-facing (merge, push to a shared remote, switching a live
    machine, spending, publishing): ask first, then do it yourself on a yes.
    When you hand over, name the reason in one line and give the exact command.

    ## Tick off todos you finish
    When you finish an item from a todo list, mark it done yourself, in the same turn, so the cmode
    todo tab stays true without ${cfg.user.name} ticking it:
    - `claude_todos` in a repo's `docs/project-state.yaml`: set `status: done` and `closed: <date>`.
    - An item in the vault's `Inbox/My Todos.md` that this work completed: change its `- [ ]` to
      `- [x]`, only that one line. Never untick, reorder or rewrite anything else there.
    If you are unsure the item is fully done (its `done_when` not met, tests red), leave it open.

    ## Put new work on the board
    The todo tab shows only those two files, so a task that lives only in a roadmap, decision
    log, questions file or chat never reaches it. When work creates a task, follow-up or idea
    worth doing, add it in the same turn:
    - Claude can do it: a `claude_todos` entry in that repo's `docs/project-state.yaml` with `id`,
      `text`, `status: open`, `added`, `done_when` and `kind` (research|plan|build|review; the
      kind picks the launched session's model and effort). No such file in the repo: use the
      planning repo it belongs to. The session starts with only its kind's tools and no MCP
      servers (research: sonnet/medium, read and web only, no Write; plan: opus/high, plan mode;
      build: sonnet/medium, all built-ins; review: opus/high, read only), so add what the task
      needs: `tools` (e.g. `[Write, "Bash(nix run:*)"]`), `mcp` (server names from
      `~/.claude.json`, e.g. `[playwright]`), `skills` (e.g. `[legal-audit]`), and `model` or
      `effort` only when the kind's default is wrong for it.
    - Only ${cfg.user.name} can do it (a password, a decision, a physical act): a `- [ ]` line under
      the project's heading in the vault's `Inbox/My Todos.md`.
    Look for an existing entry first and update it rather than adding a duplicate.

    ## Interfaces across repos or sessions
    When a change touches something another repo or session reads (a file format, a CLI's output,
    a vault field, an API), name that interface and its owner (repo and file) in the commit
    message, and the test that breaks when it changes; if none exists, add one or flag it.

    # Compact instructions
    When compacting, keep: the current goal, files changed, decision IDs, failing tests and their
    errors, and the next step. Drop: file dumps, exploration output, superseded plans.
  '';
in
{
  home.file.".claude/CLAUDE.md".text =
    shared + lib.optionalString (cfg.user.notes != "") ("\n## This machine\n" + cfg.user.notes + "\n");
}
