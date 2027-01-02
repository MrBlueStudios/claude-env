# Overnight runs

How to let Claude Code work while nobody is at the laptop. Checked on 2026-12-28 against Claude Code
2.1.358, `claude --help` and the official docs. Everything not yet tried is listed under
[Untested](#untested).

| You have | Use | Spend limit |
|---|---|---|
| One well-described job in a trusted repo | [the headless command](#the-command) | `--max-budget-usd` |
| Several jobs, or a job that needs Nix, a browser or Remote Control | [`crew-away`](#several-jobs-crew-away) | usage ceilings in percent |
| Board items Léon approved for it | [`crew-away add`](#board-items-crew-away-add) | usage ceilings in percent |
| Code you do not trust | nothing here; do not run it overnight | |

## The command

Run it on the laptop, in a terminal you leave open. First write the brief to
`~/.cache/auto/prompts/<name>.md` ([template](#the-brief)), then edit the first two lines and paste.

```bash
(
  set -eu
  repo=~/Projects/my-repo  name=my-job  model=sonnet  budget=5  hours=8
  resume=   # empty for a new run; a session id to continue one
  auto=~/.cache/auto  work=$auto/ws/$name
  if [ -n "$resume" ]; then
    sid=$resume  brief=$auto/prompts/$name.resume.md  session=(--resume "$sid")
    test -s "$brief"; cd "$work"
  else
    sid=$(uuidgen)  brief=$auto/prompts/$name.md  session=(--session-id "$sid" --name "$name")
    test -s "$brief"; mkdir -p "$auto/ws"
    git clone -q --branch main "$repo" "$work"; cd "$work"
    git switch -qc "auto/$(date +%F)-$name"
  fi
  mkdir -p "$auto/headless"; log=$auto/headless/$name-$(date +%F-%H%M)
  echo "session $sid, log $log.json"
  env -u CLAUDECODE -u CLAUDE_CODE_CHILD_SESSION -u CLAUDE_CODE_SESSION_ID \
      -u CLAUDE_CODE_CHILD_NOTES_DIR -u CLAUDE_CODE_SESSION_ATTENDED \
      -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN \
      ENABLE_CLAUDEAI_MCP_SERVERS=false CLAUDE_CODE_DISABLE_ARTIFACT=1 \
      CLAUDE_CODE_RETRY_WATCHDOG=1 CLAUDE_CODE_RETRY_WATCHDOG_MAX_USAGE_LIMIT_WAIT_MS=21600000 \
  systemd-inhibit --what=idle:sleep:handle-lid-switch --mode=block --who=overnight --why="Claude: $name" \
  systemd-run --user --scope --quiet --slice=claudeaway.slice \
      -p MemoryHigh=4G -p MemoryMax=6G -p MemorySwapMax=1G -p OOMPolicy=continue \
  timeout --kill-after=60 "${hours}h" \
  claude -p "${session[@]}" --model "$model" --effort medium \
      --max-budget-usd "$budget" --permission-mode auto --permission-prompts none \
      --strict-mcp-config --mcp-config='{"mcpServers":{}}' \
      --settings '{"sandbox":{"enabled":true,"failIfUnavailable":true,"allowUnsandboxedCommands":false,"network":{"allowedDomains":[],"strictAllowlist":true}}}' \
      --disallowedTools='mcp__*,Bash(git push:*),Bash(jj git push:*),Bash(gh:*),Bash(ssh:*),Bash(sudo:*),Bash(nh:*),Bash(nixos-rebuild:*),Bash(systemctl:*),Bash(hyprctl:*),Bash(ags:*)' \
      --output-format json < "$brief" > "$log.json" 2> "$log.err"
)
```

What the parts do:

- **Own clone, own branch.** The sandbox lets shell commands write only in the start folder and a
  temp folder. A jj workspace or git worktree keeps its history in the main repo, outside that
  folder, so commits could fail there. A clone also starts from `main`, not from a stale branch.
  Uncommitted work in the main checkout is not included.
- **Memory.** 6 GB for Claude and everything it starts, the same limits `crew-away` gives a session.
  Work done by `nix-daemon` falls outside it.
- **Time.** `timeout` ends the run after `hours`, waiting for a usage limit included.
- **Session markers.** Without the `env -u` part, a run started from inside another Claude session
  may save no transcript, and then it cannot be resumed.
- **No slash commands in the brief.** `/model` or `/advisor` in `claude -p` writes to the real
  `~/.claude/settings.json` and changes every later session. Use flags.

### What the spend cap means

`--max-budget-usd` exists and works only with `-p`. Claude Code estimates the cost itself, from token
counts at list price, and stops at the cap. Subagents count. The last response still finishes, so a
run can end a little over.

| Signed in with | What the cap limits | What you pay |
|---|---|---|
| A Claude subscription | How much of the plan one run may use, in list-price dollars | Nothing extra while inside the plan. `claude -p` draws from the same session and weekly limits as normal use |
| An API key | Estimated spend | Real money; the bill can differ from the estimate |

- **An API key wins.** `claude -p` always uses `ANTHROPIC_API_KEY` when it is set, even if you are
  signed in to a plan. The command removes it so a run cannot bill by accident.
- **Usage credits cost real money.** If they are on, work can continue past the plan's limit and is
  billed. Turn them off at claude.ai, Settings > Usage, before an overnight run.
- **Each launch gets a new budget.** Resuming starts counting from zero: two launches at 5 can use 10.
- The cap is not a percentage of the plan. Check `/usage` before and after the first few runs to learn
  what 5 dollars means for yours.

## The sandbox

**Use Claude Code's built-in Bash sandbox, with auto mode and the managed guard. No devcontainer.**
The sandbox needs `bubblewrap` and `socat`; the nixpkgs `claude` wrapper already puts both on its
PATH. `failIfUnavailable` makes the run stop if the sandbox cannot start.

Anthropic says the Bash sandbox alone is not enough for fully unattended runs and is not a security
boundary, because it covers shell commands only. We accept that for our own repos, where the risk is
a mistake and not an attacker. It is not enough for a cloned stranger's repo.

| | Protected | Not protected |
|---|---|---|
| Writes | Shell commands cannot write outside the clone and the temp folder | Claude's Edit and Write tools run outside the sandbox; only auto mode and deny rules limit them |
| Network | Shell commands reach no host, so a push or deploy from the shell fails | WebFetch and WebSearch still work, and could carry out text that Claude has read |
| Secrets | Shell commands cannot read `~/.ssh`, `~/.aws`, `~/.gnupg` or Claude's sign-in files | Most other files in your home folder are readable, the GitHub CLI login included. `**/.env` patterns are not enforced by the sandbox on Linux; the managed rules and guard still check for them |
| Escape | Claude cannot rerun a blocked command outside the sandbox | Hooks run outside it. So does anything planted in the clone that you run yourself later |
| Quota | The cap stops one run | Other sessions use the same plan |

Things that will not work inside it:

- **Package downloads.** Install dependencies first, or add only the registry to `allowedDomains`,
  for example `["registry.npmjs.org"]`.
- **Nix builds.** The docs say Unix sockets are blocked, and `nix-daemon` is one. Do not set
  `allowAllUnixSockets`: that also opens the Docker socket, which can control the host. Give Nix jobs
  to `crew-away`, which runs without this sandbox, through `nix-lane`.

### Why not a container

| Option | Licence | Verdict |
|---|---|---|
| [trailofbits/claude-code-devcontainer](https://github.com/trailofbits/claude-code-devcontainer) | Apache-2.0 | No. Archived; its README points to `coop`. Lists only Docker runtimes and turns off permission prompts |
| [Anthropic's example devcontainer](https://code.claude.com/docs/en/devcontainer) | All rights reserved, Anthropic Commercial Terms | No. An example built for Docker and VS Code. Its firewall needs `NET_ADMIN` and `NET_RAW`; not tried with rootless podman |
| [trailofbits/coop](https://github.com/trailofbits/coop) | Apache-2.0 | Not now. A real VM, so the best fit for untrusted code, but setup needs sudo, KVM and disk space |
| [Anthropic's sandbox-runtime](https://github.com/anthropics/sandbox-runtime) (`srt`) | Apache-2.0 | Try this next. Puts all of Claude Code, hooks and file tools included, behind `bubblewrap`, without a container. In nixpkgs; still a beta |

On NixOS a container also loses what the host provides: the toolchains in `/nix/store`, the managed
guard in `/etc/claude-code`, and the crew's hooks. Each would have to be mounted or copied in. The
Claude sign-in has to go in too, and code in the container can read it.

## Before you leave

- [ ] **Lid open, charger in.** `systemd-inhibit --what=sleep` did not stop a lid close: it cost an
      earlier run about ten hours. The command and `crew-away` now also block the lid switch, but
      nobody has tested that by closing the lid. If it works, a closed laptop keeps running and gets
      hot, so never put it in a bag.
- [ ] **Memory:** at least 8 GB available for one job (6 GB that must stay free plus 2 GB for the job).
      Close idle Claude sessions; each can hold 1 to 2 GB. No renders or GPU jobs beside it.
- [ ] **Disk:** at least 15 GB free on `/`.
- [ ] **Quota:** think in 5-hour windows, not hours. Two sessions once used up a window in about
      45 minutes. Check that the weekly limit has room for you tomorrow.
- [ ] **Usage credits** off.
- [ ] **Brief** says what "done" is, how to check it, and what is off limits.
- [ ] **Repo** is ours, `main` is up to date, its tests pass now, and its dependencies are available
      without a network.

```bash
free -m | awk '/^Mem/{print $7 " MB available"}'; df -h / | tail -1
grep . /sys/class/power_supply/*/online; systemd-inhibit --list --no-pager
claude -p /usage --no-session-persistence --strict-mcp-config --mcp-config='{"mcpServers":{}}'
```

### The brief

This follows [Anthropic's advice for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents):
a feature list, one feature at a time, and notes that let a fresh session continue.

```markdown
Goal: <one sentence>. Done when: <a command and its expected result>.

First, if they do not exist yet:
- write features.json: every feature with a "passes" field set to false
- write PROGRESS.md: how to run the app and its tests
- commit both

Then repeat:
1. Read PROGRESS.md, features.json and `git log --oneline -20`. Run the tests. Fix what is broken first.
2. Take the one most important feature that does not pass.
3. Build it and test it the way a user would. Only then set "passes" to true.
   Never remove or weaken a test or a feature.
4. Commit, and add to PROGRESS.md what you did and what comes next.

Rules: work only in this folder. Never push, deploy, delete data, or touch the live desktop.
Run tests in the foreground, one worker. Nobody can answer questions: take the choice that is
easiest to undo and write it under "Decisions" in PROGRESS.md. If a check blocks you, note it and
move on; do not work around it.
```

## When a usage limit stops the run

- **5-hour limit:** the run waits and continues after the reset. `CLAUDE_CODE_RETRY_WATCHDOG=1` does
  this. The process stays open, so the memory stays in use and `timeout` keeps counting.
- **Weekly limit:** if the reset is more than 6 hours away (`21600000` ms), the run ends with an error.
- **Budget cap, timeout, crash or reboot:** the run ends. The commits, PROGRESS.md and the transcript
  stay.

To continue, write `~/.cache/auto/prompts/<name>.resume.md`, for example "Continue from PROGRESS.md.
Check the branch first; every rule of your brief still holds." Then paste the command again with
`resume=<session id>`. Look at why it stopped first: a resumed run has a full new budget.

## In the morning

1. **How did it end?** `success` means only that Claude stopped by itself, not that the work is
   right; with `is_error: true` it ended on an API error. `error_max_budget_usd` means the cap was reached. An empty file means it was killed: read
   the `.err` file.

   ```bash
   jq '{subtype, is_error, total_cost_usd, num_turns, session_id, denied: (.permission_denials | length), models: (.modelUsage // {} | keys), result}' ~/.cache/auto/headless/<name>-<date>.json
   crew-away tail <session id> 30
   ```

2. **What changed?** Read the diff before you run anything from the clone, scripts and test config
   included.

   ```bash
   cd ~/.cache/auto/ws/<name> && git status --short && git log --oneline main.. && git diff main...
   ```

3. **Is it true?** Run the tests yourself, on top of today's `main`: "tests pass" in the report only
   covers the `main` the run started from. Compare claims with the diff. One earlier run reported a
   complete scan that had covered 12 of 77 repos.
4. **Bring it in.** Fetch the branch into the real repo, then use `/land`, which asks before it pushes.

   ```bash
   git -C ~/Projects/<repo> fetch ~/.cache/auto/ws/<name> auto/<date>-<name>:auto/<date>-<name>
   ```

## Never unattended

- Pushing, opening or merging pull requests, publishing, or sending messages
- Deploys, database migrations, DNS, `nixos-rebuild switch` or `nh os switch`
- Deleting files outside the clone, branches, backups or data
- Tests on the live desktop (`hyprctl output create`, `ags request`); a test like that was running
  when both desktop bars died. Use a nested compositor
- Anything with secrets, sudo, SSH, logins or payments
- Code from strangers
- `--dangerously-skip-permissions` on the host

## Several jobs: `crew-away`

`crew-away` is the crew's queue for full sessions, one Kitty window per job. It replaced
`~/.cache/auto/dispatch.py`; do not use the old script. It has no dollar cap and no Bash sandbox: its
sessions rely on the deny list, auto mode and the managed guard.

```bash
crew-away run --week-ceiling 65      # start nothing new at 65% of the week or 88% of the 5-hour window
crew-away tail <name> 30             # the last messages of one job
```

- **Queue:** `~/.cache/auto/state.json`, a list of jobs like the one below, with a brief per job in
  `prompts/<name>.md`. A job named `final-report` runs last; use it to check the others.

  ```json
  [{"name": "my-job", "sid": "<uuidgen>", "dir": "<absolute path>", "ws": 7, "model": "sonnet",
    "effort": "medium", "mcp": "none", "mode": "new", "status": "todo"}]
  ```

- **Finish line:** each brief must tell Claude to end its last message with `RUN COMPLETE`.
- **Memory:** a job starts only with 8 GB available. When memory runs low, the newest session is
  stopped and resumed later.
- **Questions:** when a job is done, the lines under "Questions for Léon" in its report (else its last
  message) are added to the vault's `Inbox/My Todos.md` with the command to resume it, and you get one
  notification.
- **Usage limits:** a stopped session is resumed once usage is under the ceilings.
- **Log:** `~/.cache/auto/dispatch.log`. `CHECK DEPTH` marks a job that finished within 10 minutes.

### Board items: `crew-away add`

An open `claude_todos` item with `unattended: true` can go into a queue without a hand-written brief.
Nothing starts by itself yet: you queue and run it. Léon says yes to each mark; a session never sets one
by itself. Only research, vet, build and chore items may run, with status `open` or `next`, their own
`model`, `effort` and `done_when`, and without `mcp` or `connectors`. `cmode lint-backlog` names every
marked item that is refused, and why.

```bash
cmode unattended --json | jq -r '.[].id'          # what may run, oldest first
cmode unattended --json | crew-away add           # queue it; an item already in the queue is skipped
crew-away run --week-ceiling 65 --dir ~/.local/state/crew-away
```

- **Once, before the first run:** start `claude` in `~/.cache/auto/ws` and accept its trust dialog.
  Without it each job ends as `UNTRUSTED`, because a session must start in its own job folder.
- **Own clones:** each job works in `~/.cache/auto/ws/<date>-<id>/`, in fresh clones of local `main`
  without a remote: its own repo, plus each repo its `paths` name. Uncommitted work and local-only commits
  are not in them.
- **Locked down:** the Write and Edit tools refuse paths outside the job folder, a call that would ask is
  refused, and `gh`, pushes, deploys, system commands and MCP are denied. API keys and tokens are removed
  from the environment. A shell command can still write elsewhere: there is no Bash sandbox.
- **Result:** when a job is done, its `auto/<date>-<id>` branch is fetched into the real repo, which changes
  no file there. `crew-land list` shows it and `/land` lands it. `dispatch.log` in the run folder says
  `FETCHED`, `NO COMMITS`, `UNCOMMITTED` (files left in the clone) or `NOT FETCHED` with the command to retry.
- **Add before you run:** a running dispatcher would overwrite what `add` queues.

## Security review of the result

[anthropics/claude-code-security-review](https://github.com/anthropics/claude-code-security-review)
is MIT, but the GitHub Action **needs an API key** (`claude-api-key` is required), so it is billed per
token and not covered by a subscription sign-in. Max, Ultra and Team plans include monthly API credits
that a linked key could use. Its README also says it is not hardened against prompt injection.

Free on our setup: the `/security-review` command built into Claude Code, which its README describes
as the same analysis. It uses the plan's normal limits. Run it in the clone in the morning.

## Untested

- **The command with the real Claude.** The wrapper was run on 2026-12-28 with a stand-in for
  `claude`: a new run and a resume, the arguments, the clone and branch, the 6 GB cap and the lid
  lock. No Claude session was started.
- Whether the budget cap stops a run on a subscription sign-in. The docs describe a local estimate
  and name no exception. Try it once with `budget=0.50` on a small brief while you watch.
- Whether the sandbox starts on NixOS, and whether `git commit` and each repo's tests work inside it.
- Waiting for a usage limit and continuing in `-p` mode, and resuming after a budget stop.
- Closing the lid with the lid switch blocked.
- Every container option, `coop` and `srt`.

Do the first real run in the daytime, with `budget=0.50 hours=1`.

## Sources

Claude Code docs: [headless](https://code.claude.com/docs/en/headless),
[CLI flags](https://code.claude.com/docs/en/cli-reference),
[costs](https://code.claude.com/docs/en/costs),
[sandbox environments](https://code.claude.com/docs/en/sandbox-environments),
[sandbox reference](https://code.claude.com/docs/en/sandbox-reference),
[retries and usage limits](https://code.claude.com/docs/en/errors),
[authentication](https://code.claude.com/docs/en/authentication).
Plan limits and `claude -p`: [Claude Help Center](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan).
Queue behaviour: `modules/home/scripts/crew-away.py`.
