{ config, lib, ... }:

# ~/.claude/CLAUDE.md: the part all four of us share, then whatever the person adds.
let
  cfg = config.claude-env;
  shared = ''
    # ${cfg.user.name} — crew conventions (claude-env, tier: ${cfg.tier})

    ## Preferences
    - NixOS with home-manager; this module manages ~/.claude. Edit it in the claude-env repo, not in place.
    - Use jj for version control in colocated repos; prefer jj commands over git
    - A git worktree of a colocated repo (T3 Code gives each thread one) has no jj repo: use git
      there, on a branch, and never run `jj git init` in it. The main checkout stays jj.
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
    After you write or edit a `.svelte` or `.svelte.ts` file, run
    `npx -y @sveltejs/mcp svelte-autofixer <file>` and fix what it reports;
    `npx -y @sveltejs/mcp get-documentation "<section>"` has the docs.
    An MCP server that is off by default is in `~/.claude/mcp-on-demand.json`; a todo's `mcp:` can name it.
    Ask for compact output (`--json` + `--jq`, `-l`, `--stat`) instead of full dumps.
    Two MCP calls have a cheaper CLI (claude-env research/mcp-vs-cli.md); use it where you have Bash:
    - Context7 `resolve-library-id`: `DO_NOT_TRACK=1 npx -y ctx7@0.13.4 library <name> "<query>" --json | jq -r '.[:5][]|[.id,.title,"\(.totalSnippets) snippets","trust \(.trustScore)","score \(.benchmarkScore)",.description[:100]]|@tsv'`
      (`query-docs` stays on MCP).
    - Cloudflare `docs`: `DO_NOT_TRACK=1 npx -y cf@1.2.0 docs search "<query>" | jq -r '.[]|"## \(.title)\n\(.url)\n\(.description)\n"'`;
      if the snippets lack the answer, `curl -sS -H 'Accept: text/markdown' <url>`.
    Choose the language per tool, as a lead developer would: what it does, speed and memory that matter
    there, libraries, how well we can write, test and maintain it, and its licence. Rust is a strong first
    candidate for anything always running or hot; Blood, Rattle, assembly or a mix are fair candidates
    where a measurement or a clear reason favours them. The stack defaults above are starting points, not
    limits. Name the choice and the reason in the plan, and measure before rewriting something that works.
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
      `text`, `status: open`, `added`, `done_when` and `kind`. No such file in the repo: use the
      planning repo it belongs to. The launched session gets only its kind's preset, so choose
      the kind and fill in what the task needs before you add it:
      - `kind`: research (sonnet/medium, read, web, write the finding, read-only fetch), vet
        (sonnet/medium, clone + `just vet` + verdict, never run it), plan (opus/high, plan mode),
        build (sonnet/medium, all built-ins), chore (haiku/low, one small change), review
        (opus/high, read-only diff review), audit (opus/high, findings with a named skill).
      - `tools` beyond the preset (e.g. `[Bash]` to run a trial), `mcp` (names from
        `~/.claude.json` or `~/.claude/mcp-on-demand.json`, e.g. `[playwright]` for live pages), `skills` (e.g. `[legal-audit]`),
        `connectors: true` only when it needs Gmail, Calendar or Drive.
      - `model` and `effort` on every item, judged for this task (the kind gives the shape, not
        the difficulty; lint flags an item without them). `model` is how much judgement it needs:
        haiku for mechanical edits, sonnet for normal building and research, opus for security,
        money, architecture, legal or anything where a subtle mistake is expensive,
        `local:<ollama model>` for offline, private or free bulk work and where an uncensored
        model is the point (slow on this laptop's iGPU). Pin `claude-opus-5-5` instead for LLM
        pretraining work (training data, tokenizers, architectures, optimizers, scaling) and for
        research on cryptography, number theory, complexity theory or quantum algorithms: 5.6
        reroutes those to 5.5. Pin `claude-opus-5` for advanced biology (virology,
        toxicology, molecular design), which 5.6 reroutes there. Do not pin for cybersecurity:
        5.5 has the same classifiers. `effort` is how much thinking comes
        before acting: low when the steps are obvious, medium with a few decisions, high or
        xhigh when it is ambiguous, has many parts or is hard to undo. When it differs from the
        kind's default, say why in a comment on the `model:` line.
      - `paths`: the note or docs the session should read; the first three are put in its prompt.
      - `unattended: true` lets an away run take the item with nobody watching. Set it only after
        ${cfg.user.name}'s yes for that item, never by yourself. For research, vet, build and chore, without
        `mcp` or `connectors`, and not when it needs a login, a download over 500 MB or a render.
      Then run `cmode lint-backlog`; it names any item that would launch badly.
    - Only ${cfg.user.name} can do it (a password, a decision, a physical act): a `- [ ]` line under
      the project's heading in the vault's `Inbox/My Todos.md`, and in the same turn its guide:
      `Guides/<slug>.md` in the vault (format: the my-todo skill, §3), linked on an indented
      `[[Guides/<slug>]]` line under the item. A decision gets one too: the options, your
      recommendation and what to reply. `cmode lint-backlog` names items without a guide.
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
