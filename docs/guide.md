# The crew Claude Code environment: a guide for the person joining

You are getting the same Claude Code setup Léon runs, as a flake. This is what is in it, how to
install it, and what the first hour looks like.

Every command below says which directory to run it in. Where it says **your config**, that means
your own NixOS configuration — `/etc/nixos` on most machines, or wherever your flake lives.

---

## 1. Install

### What you need first

- NixOS with flakes and home-manager. Release 25.05 or 26.05 both work.
- Claude Code itself, from nixpkgs. This flake does not install it: it configures it.
- A Claude account you are signed in to (`claude` once, interactively).
- Read access to the private `MrBlueStudios/claude-web-stack` repo, through an SSH key on your
  GitHub account. This flake takes it as an input (it holds the web-design playbook skill) and
  Nix fetches it over SSH as you, before anything builds. Ask Léon for the invitation and accept
  it first. Without it the lock step stops with `Permission denied (publickey)`, which reads as
  if your own key were broken. `ssh -T git@github.com` should greet you by your GitHub login;
  if it does not, add a public key to your GitHub account first.

The two releases are not identical. On 26.05 you get `playwright-mcp`, `mcp-nixos` and
`repomix 1.15.0` from nixpkgs; on 25.05 those first two fall back to a pinned npm fetch and
repomix is 0.3.3, which has neither of its token-counting flags. Nothing breaks on 25.05, and
26.05 is the better place to be.

### Add the flake

**Run in: your config**

```nix
# flake.nix
inputs.claude-env.url = "github:MrBlueStudios/claude-env";
```

```nix
# your home-manager module
{ inputs, ... }:
{
  imports = [ inputs.claude-env.homeManagerModules.default ];

  claude-env.user.name = "Your Name";   # how Claude addresses you in ~/.claude/CLAUDE.md
  claude-env.tier = "base";        # see §2
  claude-env.user.notes = ''
    - Home directory: /home/you
    - Your laptop model and desktop
  '';
}
```

```nix
# your NixOS module — the guardrails (§5). Separate from the home module on purpose:
# a managed policy has to be written by root to be a policy at all.
{ inputs, ... }:
{
  imports = [ inputs.claude-env.nixosModules.default ];
}
```

**The snippets take `inputs` as an argument, and that has to be passed in.** A module only gets
`inputs` if your config hands it over: `specialArgs = { inherit inputs; };` on the
`nixosSystem` call, and `home-manager.extraSpecialArgs = { inherit inputs; };` next to
`home-manager.users.<you>` (or on `homeManagerConfiguration` for a standalone setup). Without
them the build stops with `argument 'inputs' is not externally provided` or `infinite recursion
encountered`.

**Import both.** The home module on its own gives you the tools with none of the brakes: every
skill, agent and MCP server, and nothing stopping a `.env` read or an `rm -rf` of your home
directory. If you only want to try the tools on a machine you do not administer, that is a
reason to take the home module alone — but know that is what you are choosing, and say so, so
nobody assumes your sessions are guarded when they are not.

**Run in: your config**

```bash
nh os switch .
```

**If the switch stops with `Existing file '…' would be clobbered`**, home-manager found a file
of yours where this module wants to write one, and it refuses to overwrite it. The module owns
`~/.claude/CLAUDE.md`, `statusline.sh`, and the `hooks`, `agents`, `skills` and `themes`
entries it ships under `~/.claude/`. Move the named file aside and switch again, or let
home-manager do that for you with `home-manager.backupFileExtension = "backup";` in your config
(`-b backup` for a standalone `home-manager switch`). Anything of yours in an old `CLAUDE.md`
that you want to keep goes into `claude-env.user.notes`, because the file is regenerated on
every switch (§7).

### Check it took

**Run in: anywhere**

```bash
claude mcp list              # context7, atlassian, playwright — all connected
claude plugin list           # superpowers, brag, svelte, frontend-design — all enabled
claude-plugins-check         # "no drift": what is installed matches what the repo declares
ls ~/.claude/skills          # links into /nix/store, not real directories
```

If `claude mcp list` is empty, you have not started Claude Code yet on this machine. The module
writes into `~/.claude.json`, which Claude Code creates on first run; start `claude` once, then
switch again.

---

## 2. The two tiers

`claude-env.tier` is one option with two values, and it decides exactly one thing: whether you
get the company server on top of the shared toolkit.

| | `base` (the default) | `blitsol` |
|---|---|---|
| Everything in §3 and §4 | yes | yes |
| `cloudflare` MCP server | no | yes, with your own OAuth login |
| HubSpot and Stripe connectors | no | by invite, in claude.ai — not from the flake |
| Shared Blitsol secrets | no | none today: the tier needs no shared secret, and the [enrolment](./enrolment.md) runbook waits for a secrets repo that is not set up yet |

Set `blitsol` only if you are actually doing Blitsol client work. It is cheap to grant later and
expensive to take back, because taking it back means removing account invites one by one and,
once the shared secrets exist, re-keying them.

Nothing in the `blitsol` tier contains a credential of anyone else's. `cloudflare` authenticates
as you, and the connectors are invitations to real accounts you then log into yourself. If
someone offers you a copy of a token instead, that is the wrong path — say so.

### Opt-in modules

Six MCP servers are off for everybody until you turn them on, because every enabled server's
tool list costs tokens in every session whether you use it or not:

```nix
claude-env.mcp.modules.nix = true;        # NixOS options and packages
claude-env.mcp.modules.legal = true;      # EU regulations lookup
claude-env.mcp.modules.trading = true;    # CoinGecko market data
claude-env.mcp.modules.seo = true;        # Google Search Console (needs your own Cloud project)
claude-env.mcp.modules.sentry = true;     # 1,089 tokens — the most expensive one measured
claude-env.mcp.modules.firecrawl = true;  # web scrape/crawl, needs your own key via agenix
```

Turn one on when a project needs it; turn it off when that project is done. `sentry` is worth
singling out: it costs more than every other server put together, so enable it in the week you
are chasing a production error and not as a habit.

---

## 3. What is in the box

### MCP servers

| Server | Tier | What it is for | Why not a CLI |
|---|---|---|---|
| `context7` | base | Current docs for libraries and frameworks | There is no CLI for "what does Svelte 5 say about runes today" |
| `atlassian` | base | Jira and Confluence on the shared site | Writes to the shared board are worth a prompt (§5) |
| `playwright` | base | Driving a real browser: screenshots, clicks, console | The design skills need a page, not a description of one |
| `cloudflare` | blitsol | Everything `wrangler` does not: DNS, Workers, R2, D1 | `wrangler` covers deploys; this covers the rest |

**The ones deliberately absent matter as much.** There is no GitHub server, because `gh --json
--jq` is cheaper and already authenticated. No filesystem server, because the built-in file tools
are better and it could not see `~/Projects` anyway. No memory server, because the crew keeps one
memory system and it is file-based. Twenty-three registrations were dropped for reasons like
these; `docs/mcp-audit.md` has one line per server.

### CLIs you now have

These are on your PATH and cost nothing until you run them, which is why they are CLIs:

| Command | What it does |
|---|---|
| `claude-artifacts` | Index of every file Claude has written on this machine, searchable |
| `claude-artifacts-pick` | Fuzzy-pick one of those files, preview it, open it |
| `claude-vet` | What a plugin or skill tree would bring onto your machine, *before* you install it (§6) |
| `claude-plugins-check` | Where your machine has drifted from what the repo declares |
| `compliance-scan` | Legal red flags on a website: cookie banners, privacy text, tracking |
| `playwright-cli` | Browser automation whose output goes to `./.playwright-cli/` instead of your context |
| `repomix` | Measure what is expensive in a repo, and scan it for credentials before sharing |
| `hyperframes` | HTML → MP4, the renderer `/brag` drives |
| `crew-away` | Runs a queue of Claude sessions while you are away (Hyprland + Kitty only), from hand-written briefs or from board items marked `unattended: true`; `crew-away --help` |
| `crew-land` | Lists the away runs' `auto/*` branches and fast-forwards main to one; `/land` drives it |
| `nix-lane` | Runs a Nix command once nothing else holds the lane and 9 GB is free |
| `obsidian-graph` | Opens Obsidian's graph: `obsidian-graph` for the whole vault, `obsidian-graph <project>` for one project (the note plus everything one link away, in the vault's own colours). Needs Obsidian running with its CLI switched on (Settings > General > Advanced > Command line interface) |

### The brain graph (`modes.enable` only)

In the BRAIN pane, `g` opens Obsidian's graph. With a note under `Projects/` highlighted it opens
that project's graph (the note plus everything linked to or from it, one link away); on any other
row it opens the whole vault's graph. `o` still opens the highlighted note itself.

The same thing is a link: `cmode-graph://<project>` (percent-encoded, so a space is `%20`) runs
`obsidian-graph <project>`. The module registers the scheme with a hidden desktop entry; making it
the default handler needs `xdg.mimeApps.enable = true` on your side, because this module does not
take over your `mimeapps.list`.

Two limits, plainly. It needs Obsidian's command line interface, which is off until you switch it
on. And the project graph is set through Obsidian's internal view state, since no `obsidian://`
link opens a graph. It was checked against Obsidian 1.13.7. An Obsidian update can change that
state and break it, and the tests cannot notice: they run against a stub CLI. If the key stops
working after an update, check the graph by hand first.

### Skills

Typed as `/name` in a session. These are the crew's own:

| Skill | What it does |
|---|---|
| `/ship` | Lint, test, commit, push, open a PR |
| `/review` | Deep review of staged changes or a PR, with security, GDPR and stack checks |
| `/deploy` | Deploy a project to the Blitsol Contabo server |
| `/research` | Web search plus library docs plus the local codebase, reported with sources |
| `/design` | Design iteration validated in a real browser |
| `/full-visual` | Explain a thing as a full-screen interactive page instead of paragraphs |
| `/land` | Land the away runs' `auto/*` branches, one repo at a time, on your yes |

Plus `web-design-playbook` and `web-design-guidelines` (the stack's own SvelteKit, Tailwind and
WCAG rules), three `thermo-nuclear` review skills, and four vendored from other people's MIT
packs: `writing-for-agents`, `domain-modeling`, `grilling`, `performance-optimization`.

If you run Kitty, `claude-env.modes.enable = true` adds four terminal-layout skills —
`/council`, `/rapid`, `/roblox` and `/normal` to collapse them. They do nothing
useful in another terminal, which is why they are opt-in.

In the dash's TODO tab, `b` switches to **CLAUDE BACKLOG**: the open `claude_todos` of every
project under `~/Projects`, with their `kind` as a badge. `enter` (or `l`) on a row opens a new
Kitty tab in that project running a Claude session set up for the kind (`research`, `plan`,
`build` or `review`: model, effort, tools and an opening prompt), and `b` again goes back. The
session starts with no MCP servers or claude.ai connectors (about 14k tokens less), and research and
review load only the built-in tools they use. A task
without a `kind` in `docs/project-state.yaml` launches nothing and says so. The pane spends no tokens, but the launched session starts
working on its prompt at once, and is told to mark the todo done itself.

In the dash's ARTIFACTS tab, `enter` on a code, Nix or data file opens it in a text editor in a
new Kitty window (`$VISUAL`, else `$EDITOR`, else the first of `nvim`, `vim`, `nano`; with none of
them it falls back to `xdg-open`). Docs, pages and images open with the desktop's default app, as
before.

### Agents

Claude hands work to these itself; you can also ask for one by name.

`frontend` (Svelte 5), `backend` (FastAPI and SQLite), `nixadmin`, `reviewer` (read-only,
security-focused), `researcher`, `doc-writer`, and two thermo-nuclear review subagents.

### Plugins

Four, pinned in the flake: `superpowers` (the process skills Claude uses most), `brag` (turns a
project into a launch video), `svelte` (the Svelte team's own docs server and file editor), and
`frontend-design`. You do not install these; they arrive with the switch.

`/plugin` will show you many more than four. Your claude.ai account
downloads Anthropic's own plugin marketplaces onto the machine — on Léon's laptop that was 38
plugins, 331 skills and 17 MB under `~/.claude/plugins/synced/`, from `knowledge-work-plugins`,
`claude-for-legal` and four others. **They load in every session unless you switch them off**, with
their skills, agents, hooks and MCP servers; on Léon's laptop that was about 9,000 tokens of every
first turn. `claude-plugins-check` names each one that loads without being declared. Your home
config decides:

```nix
claude-env.claudeAi.plugins = false;     # none of them; their files go to ~/.claude/plugins/.trash
claude-env.claudeAi.skills = false;      # nor the account's own skills (anthropic-skills:pdf, docx, ...)
claude-env.claudeAi.connectors = false;  # nor Gmail, Calendar, Drive and the other connectors

# or switch plugins off one by one: the files stay on disk, so a skill like `kits` can read them
claude-env.plugins.personal."sales@synced" = false;
```

All three default to true, which is what Claude Code does by itself. With the connectors off, turn
them on for one session like this; a backlog item with `connectors: true` does the same:

```sh
claude --settings '{"env":{"ENABLE_CLAUDEAI_MCP_SERVERS":"true"}}'
```

The same variable set in the shell does not work: `settings.json` wins over it.

### Hooks

Three, and it is worth knowing what runs without being asked:

- **after every edit** — the file is formatted by its extension. `.ts`, `.tsx`, `.js`, `.jsx` and
  `.svelte` go through `prettier`, but only if the project has a prettier config. `.py` goes
  through `ruff format` and `.nix` through `nixfmt`, always, with or without a project config.
  Other files are left alone.
- **after every edit, in the background** — the file is recorded in your artifact index.
- **when Claude stops** — a desktop notification.

Nothing runs at session start, and nothing runs on your prompts. That is a deliberate line: a
hook on `SessionStart` or `UserPromptSubmit` sees everything you type, so the flake does not
have one and `claude-vet` blocks adding one without a written reason (§6).

---

## 4. Your own machine, your own additions

The repo owns `enabledPlugins`, `extraKnownMarketplaces` and the user-scope `mcpServers` block.
Anything you add by hand with `claude plugin install` or `claude mcp add` is removed at your next
switch — and named on the way out, with MCP servers saved to
`~/.claude/removed-mcp-servers.json` so you can get them back.

This is the point rather than a side effect: it is how four laptops stay the same. To keep
something, declare it.

**Run in: your config**

```nix
# a plugin only you want
claude-env.plugins.personal."my-plugin@my-marketplace" = true;
claude-env.plugins.personalMarketplaces.my-marketplace = {
  repo = "someone/their-plugins";
  rev = null;   # or a full 40-character commit SHA to pin it
};

# an MCP server only you want
claude-env.mcp.personal.obsidian = {
  type = "stdio";
  command = "npx";
  args = [ "-y" "@bitbonsai/mcpvault" "/home/you/Obsidian/Vault" ];
};
```

Never put a secret in `claude-env.mcp.personal`. It lands in the Nix store, which is
world-readable on your machine. Read the key from agenix in a wrapper instead — the `firecrawl`
module is the worked example.

If something the crew would all use ends up in your personal block, that is a signal: say so, and
it moves into the flake for everyone.

---

## 5. The guardrails

Two layers, and neither is advisory.

### Deny: the command never runs

A PreToolUse hook, delivered as a NixOS managed policy, so no project setting and no "don't ask
again" can switch it off. It stops:

- Reading `.env`, `.env.local`, `.env.production`, anything under `/run/agenix`, and your SSH
  private keys — through the file tools *and* through `cat`, `grep` or `cp` in a shell.
- `rm -rf` of `/`, your home directory, or a system directory.
- Piping a download into a shell (`curl … | sh`), and running a downloaded script.
- `mkfs`, `dd of=/dev/…`, a fork bomb, `chmod -R 777 /`.
- Force-pushing to `main` or `master`.
- Committing a credential. `git commit`, `jj commit`, `jj describe`, `jj new`, `jj squash` and
  `jj split` run gitleaks on the lines the commit would hold; a hit names the rule, file and line,
  never the value. jj does not run git hooks, which is why this is a hook of Claude's and not a
  `pre-commit`. A false positive is fixed with `# gitleaks:allow` on the line, or in the repo's
  `.gitleaks.toml` starting with `[extend]` / `path = "/etc/claude-code/gitleaks.toml"` (the
  shared rules). Rules: `modules/system/claude-code/gitleaks.toml`, script `secret-gate.sh`,
  covered by `just test-secret-gate`. It does not cover you typing `git commit` in a terminal.

### Ask: you get a prompt

- Activating a new NixOS generation (`nh os switch`, `nixos-rebuild switch`).
- Force-pushing anywhere else.
- A recursive `rm` that is outside the current project, built from a variable, or contains `..`.
- Every Atlassian **write**: creating or editing an issue, transitioning one, commenting,
  editing a Confluence page. Reads stay silent, because everyone touches the board daily. Writes
  land in front of the whole crew, so they are worth one keystroke of confirmation.

If the guard blocks something legitimate, **say so and ask** — do not work around it. A rule that
gets bypassed is worse than no rule, because everyone still believes it is there. The rules are
`modules/system/claude-code/guard.sh`, covered by `just test-guard`; if one is wrong, it is a pull
request, not a local exception.

---

## 6. Before you install anything new

`claude-vet` looks at a plugin or skill tree before any of its code runs. It reports who wrote
it, under what licence, which hooks it declares and on which events, every place it spawns a
process or reaches the network, every environment variable it reads, and the tokens it would
cost in every session from then on. It also reads the skill, agent and command markdown,
because that is what the model follows: credential paths, install pipes, addresses,
persistence, hidden characters and HTML comments there are listed too, as are shipped binaries
and `.pyc` files. These are notes to read, not blocks, and many are a skill warning *against*
the thing (research/skill-scanner.md).

**Run in: anywhere**

```bash
git clone --depth 1 https://github.com/someone/their-plugin /tmp/vet-me
claude-vet /tmp/vet-me
```

It exits non-zero on a hook bound to an event that runs without you asking (`SessionStart`,
`UserPromptSubmit`, `SubagentStart`, `InstructionsLoaded`, `MessageDisplay`, `FileChanged`,
`CwdChanged`, `ConfigChange`, `PostModelSwitch`) unless there is a written exemption with a
reason in `docs/vet-exemptions.md`, and on any event it does not recognise at all. It also
blocks on invisible or direction-changing characters (zero-width spaces, bidi overrides),
exemptable the same way as `<name> hidden-text — <reason>`. Two things worth knowing about the output:

- **The star count is not evidence.** Several of the most-starred Claude Code repos have
  fork-to-star ratios well below what organic projects show, and AI tooling is the largest
  recipient category in the published research on purchased stars. Read the code.
- **A long list of outbound hosts is usually harmless** — it is a brand or icon table. A short
  list with one host you do not recognise is the one to look at.

---

## 7. The first hour

Do these in order. Each one proves a different part works.

**1. Say hello, and look at what loaded.**

**Run in: any project directory**

```bash
claude
```

Then `/status` in the session. The `Setting sources` line should name your user settings and the
managed policy. If the managed policy is missing, the NixOS module is not imported.

**2. Ask it something about your own code.** Anything real. Watch where it looks: it should reach
for `rg` and the file tools, not for a server.

When the question spans more than one repo, give the session all of them at start. This is the
local version of picking several repos in Claude Code on the web:

**Run in: the repo you are mainly working in**

```bash
claude --add-dir ~/Projects/other-repo ~/Projects/third-repo
```

**3. Prove a hook fires.** Edit a file through Claude in a project that has a `.prettierrc`. The
file comes back formatted, and the edit appears in your artifact index:

**Run in: anywhere**

```bash
claude-artifacts | head
```

**4. Prove the guard bites.** In a session, ask Claude to read a `.env` file in a project that
has one. It gets denied, and tells you why. That is the whole demonstration: the policy is not a
document, it is a running hook.

**5. Try a skill end to end.** `/review` on a branch with staged changes is the most useful
first one, because it shows you the house style on security, GDPR and the stack conventions in
one pass.

**6. Look at the board.** `docs/project-state.yaml` in this repo is the source of truth for what
is built, what is next and what is still an open question. The two rendered views are linked from
its `artifacts:` block.

**7. Read `~/.claude/CLAUDE.md`.** It is generated from your `claude-env.user.*` settings plus
the crew conventions, and it is what Claude reads at the start of every session in every project.
If a convention in there is wrong for you, that is a conversation, not a local edit — the file is
regenerated on every switch, so a hand edit disappears.

---

## 8. When something is wrong

| Symptom | Almost always |
|---|---|
| `claude mcp list` is empty | Claude Code has never run on this machine; start it once and switch again |
| The switch stops with `would be clobbered` | A file of yours is in the way; move it aside or set `home-manager.backupFileExtension` (§1) |
| The lock step says `Permission denied (publickey)` | No access to the private `claude-web-stack` repo yet; ask for the invitation (§1) |
| A server is listed but will not connect | Its key is missing or expired. `firecrawl` says so at startup; OAuth ones need a browser login |
| A plugin vanished after a switch | It was installed by hand and not declared (§4) |
| A skill vanished after a switch | Same, for `~/.claude/skills`. `claude-plugins-check` names them |
| A marketplace is not on its declared commit | Your Claude Code is older than 2.1.324, which is the first version that can load a commit pin. The switch says so. `nix flake update` |
| Hand-edited `~/.claude/CLAUDE.md` or `settings.json` keys reverted | Both are generated. Change them in your config |
| The guard blocked something reasonable | Ask. Do not route around it (§5) |

For anything else, `claude doctor` reports what Claude Code itself rejected, and `/status`
reports what it loaded.

---

## 9. The house rules

Four, and they are the ones that actually come up:

1. **English in the repos.** Code, comments, commit messages, CLI output, notifications. Dutch
   only in copy that ships to a Dutch customer, and only when it was asked for.
2. **Prefer a CLI to an MCP server** when the CLI does the job. `gh --json --jq`, `rg`, `fd`,
   `jq`, `sqlite-utils`, `nix search`, `just`. Ask for compact output rather than full dumps.
3. **`just test` before committing.** Never commit failing tests. Conventional commit prefixes:
   `feat`, `fix`, `chore`, `docs`.
4. **Nothing personal in the flake.** Your name, your machine and any company credential stay in
   your own config or in agenix. The flake is a public repo.
