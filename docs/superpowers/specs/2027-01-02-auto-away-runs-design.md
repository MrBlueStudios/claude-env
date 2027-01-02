# Automatic away runs: design

2027-01-02 · board item `ct-auto-away-runs` · status: approved by Léon on 2027-01-02; stages 1 and 2 built the same day, nothing starts by itself yet

`crew-away` starts by itself when the laptop is left alone, takes approved items from the board, and steps
aside when someone returns.

## Context

The board holds far more open items than anyone launches by hand. `crew-away` already
runs a queue of Claude sessions, but a person has to write the queue and start it. This plan lets it
start by itself, take only items Léon approved, and get out of the way when he returns. It extends
`crew-away`; there is no second dispatcher.

**Checked on the laptop, and what it changed**

| Found | Effect on the plan |
|---|---|
| The idle suspend comes 30 minutes after the idle lock | Starting after 20 locked minutes fits, with 10 to spare |
| `crew-away` blocks `idle`, which also stops the screen-off timer | Automatic runs block only `sleep` |
| On 19 December usage climbed from 90% to 100% after the 88% ceiling was hit: it stops new starts, not running jobs | Limits must also pause running jobs |
| An unreadable weekly figure counts as 0% | It must count as "do not start" |
| Nothing sets logind's `LockedHint` here | The lock signal is the `hyprlock` process |
| A checkout can sit on top of local commits that must not be pushed | Jobs start from `main`, in their own clone |

## Decisions

Léon's (2027-01-02):
- Lid open only.
- Research, vet, build and chore may run; plan items never.
- Léon says yes per item.
- No standing reserve in the 5-hour window, but he can set one for a day.
- Everything stops when 20% of the week is left.
- A pause button, and warnings when a run uses a lot.
- Free and local models are in the first release, so automatic starts wait for that lane.

Everything else below is my call.

### 1. Start signal

A user timer runs `crew-away auto` every 5 minutes. It starts a run only when all of these hold:

- **Locked for 20 minutes.** `hyprlock` was seen running, with the same process id, at each check over
  20 minutes. A gap of over 10 minutes between checks resets the count, so opening a suspended laptop
  does not start a run while he types his password.
- **Or `crew-away leave`**, which locks the screen and skips the 20 minutes.
- Mains on (`AC0/online`), lid open, 8 GB memory available (the existing gate), 15 GB disk free.
- Not paused, no other `crew-away` running (a lock file), and at least one job ready.

The run holds a `sleep` lock only. The screens still go dark, hypridle's suspend is refused, and closing
the lid always suspends. That makes it safe in a bag and keeps the open lid test out of this release.
When a run ends and the screen has been locked for over an hour, `crew-away` suspends the laptop itself,
because hypridle will not try again.

### 2. When someone returns

The return signal is `hyprlock` ending. Unplugging the charger, `crew-away pause` and the weekly floor
take the same path:

1. Nothing new starts.
2. Running jobs stop at the next step. Each session gets a `PostToolBatch` hook, which Claude Code runs
   after a group of tool calls and before the next model call. If the stop file exists, the hook returns
   `continue: false`, so no test run or commit is cut in half.
3. `crew-away` closes that session. One still busy after 5 minutes is closed anyway.
4. Jobs go back to `todo` and resume in the next absence, through the resume code that exists.
5. One notification: finished, paused, 5-hour window left and its reset time, and the report's path.

Sessions open on the hidden workspace `special:away`, which needs only a different `ws` value.

### 3. Which board items, and how they are marked

An item runs only with `unattended: true` in its `claude_todos` entry. Claude proposes a short list,
Léon answers once, Claude sets the marks. A session never marks an item by itself.

`cmode` refuses a marked item, with the reason, when:
- its kind is not research, vet, build or chore
- its status is not `open` or `next`
- `done_when`, `model` or `effort` is missing
- it uses `mcp` or `connectors`
- its text needs a login, a download over 500 MB, a render or Léon himself (judged when proposing it)

`cmode lint-backlog` prints these reasons, and the backlog pane shows an `away` badge. Oldest `added`
goes first, and paused jobs go before new ones. A job already in the run's state is not picked again, so
finished work waiting for Léon is not redone.

### 4. Usage

| Limit | Rule |
|---|---|
| Week | At 80% used, running jobs pause and no Claude job starts |
| 5-hour window | No reserve. New jobs start below 95%; at the limit jobs wait for the reset and resume |
| Reserve, when wanted | `crew-away reserve 40` keeps 40% of the window free until midnight and pauses running jobs to do so |
| At once | 2 jobs, and only if memory allows |
| Per job | 2 hours of running time, then it stops and is reported as too long |
| Warnings | 5-hour window at 75% and 90%; week at 50% and 70%; one absence using over 10 points of the week |

- **Pause:** `crew-away pause 4h`, `crew-away pause` (until turned off), `crew-away pause off`. Key `p` in
  the cmode todo tab toggles a 4-hour pause, and its header shows paused or on.
- **Risk of the 80% rule:** a run early in the week can use most of it, leaving 20% for the rest. The
  warnings show it, and `reserve` or `pause` stops it. The idea of using spare room on the last day is
  dropped, because it conflicts with the 20% floor.
- **Warnings appear on the laptop and in the report, not on the phone.** Phone alerts need an ntfy
  secret only Léon can add, so they come later.

### 5. Free and local models

Measured earlier: a local 8B model needs about 10 minutes to read a full Claude Code start, and a 12B
about 70. This lane is therefore for small scripted jobs, not board sessions.

- `ct-local-model-fit`, then `inbox-435-offload-lane-plan`, decide the jobs, the models and their licences.
- The runner's part is fixed here. When no Claude job may start and none is running, it runs one
  `lane: free` job at a time. The result is saved as `unchecked`, and a Claude job reviews it once there
  is room.
- Hosted free models get public text only (decided 2026-11-25). Private text stays on local models.

### 6. What a run may never do

| Never | What enforces it |
|---|---|
| Push, or touch a live checkout | Each job works in fresh clones of `main` under `~/.cache/auto/ws/<job>/`, with the remote removed. `git push` and `jj git push` are also denied |
| Write files elsewhere | `permissions.blockWritesOutsideWorkingDirectories`; the session starts in its job folder |
| GitHub writes, PRs, messages | `gh` is denied as a whole; public pages are read with `curl`; no MCP servers or connectors |
| Deploy, sudo, ssh, system changes | The existing deny list plus `wrangler`, `systemctl`, `hyprctl`, `kitten`, `npm publish`, `crew-land` and `crew-away` |
| Spend | API keys are removed from the environment, and usage credits are off (Léon checks once) |
| Delete, read secrets | The managed guard, as today |
| Wait on a question | `permissions.denyInsteadOfPrompting`: a call that would prompt is refused and the job goes on |

**Known gap:** without the Bash sandbox, a shell command can still write outside the job folder. Auto
mode and the guard are the only check. Léon accepted build and chore on that basis. Once
`overnight-first-test-run` shows that the sandbox works on NixOS, switch it on here.

### 7. Results and the morning report

When a job is done, `crew-away` fetches its `auto/<date>-<id>` branch into the real repo. That adds a
branch and changes no files, and `crew-land list` and `/land` already handle such branches. Merging and
pushing stay Léon's yes. The board item closes when its branch lands.

`crew-away` writes the report itself, without a model: `~/project-brain/Reports/away/<date>.md`, one
section per absence. Each job gets its result, time, branch, diff size, `CHECK DEPTH` flag and the
command to open it. Above the jobs: usage before and after, warnings, why the run stopped, and the
`/land` list. Questions still go to My Todos through the existing `ask()`.

## Smallest first version

Stages 1 to 4 with the timer off, started by hand with `crew-away leave`. That is what the trial tests.
Stage 5 adds the free lane, and only then is the timer switched on, as Léon chose.

| Stage | Change | Files |
|---|---|---|
| 1 | `unattended` check, badge, lint; `cmode unattended --json` prints `{id, project, dir, paths, args, prompt}` per ready item. Reuses `read_backlog`, `backlog_problems`, `launch_argv` with an away closing text | `cmode.py` |
| 2 | Job folder with clones, lock-down settings, longer deny list, fetch of the finished branch. Jobs may carry `args`, used by `plan()` instead of model, effort and mcp | `crew-away.py` |
| 3 | Step-aside hook (`crew-away _step`), weekly floor, reserve, pause, warnings, time cap. Key `p` in the todo tab | `crew-away.py`, `cmode.py` |
| 4 | `auto`, `leave`, `status`, lock file, report; timer behind an option that is off by default, modelled on `claude-sessions` | `crew-away.py`, `modes.nix`, `options.nix` |
| 5 | Free lane, then the timer on for this laptop | `crew-away.py`, private nix-config |

- State lives in `~/.local/state/crew-away/`, apart from the hand-made queue in `~/.cache/auto`.
- The brief reuses the rules of the 19 December header, kept as one constant in `crew-away.py`.
- A job clones its own repo plus any repo its `paths` name, such as `crew-vault`, at the same relative
  paths as under `~/Projects`.
- The same change updates `docs/overnight-runs.md`, and the board rules in `user-config.nix` get one
  line about `unattended`.
- **Interface:** `cmode unattended --json` (owner `cmode.py`) is read by `crew-away.py`. A test in
  `tests.sh` feeds the real output to `crew-away`, so a changed field breaks it.

Left out: lid-closed runs, a bar widget, phone alerts, clean-up of old clones, audit and review items.

## Tests

In the `crew-away` self-test, with its existing fake system:
- starts at 20 locked minutes, not at 15; a changed process id or a 10-minute gap resets the count
- does not start on battery, with the lid closed, when paused, with low memory, or with no ready job
- on unlock: nothing starts, a job whose hook fired is closed and `todo`, a busy one is closed at 5
  minutes, and the next absence resumes it with the same session id
- unplugging, pause and 80% of the week take that same path; an unreadable week starts nothing
- a reserve of 40 pauses at 60% and ends at midnight; each warning fires once per window
- the clone has no remote, the brief and settings carry the lock-down, the inhibitor is `sleep` only
- a finished branch reaches the real repo and leaves its working copy unchanged (real git, throwaway repos)
- the report for one done, one paused and one failed job; a second absence adds a section
- hand-made queues behave as before (every current test stays green)

In `tests.sh`: each refusal reason of the `unattended` check, an unmarked item never in the output, the
real-output interface test, and `_step` with and without the stop file and inside a subagent (where it
must not report the main session as stopped). In the Nix evaluation tests: the timer is absent by default.

## What building stages 1 and 2 added

- **Trust comes first.** A job must start in its own folder. `crew-away`'s usual fallback, `~/Projects`, would
  make every live checkout a working directory and so writable. Without an accepted trust dialog for
  `~/.cache/auto/ws` the job fails as `UNTRUSTED`. Accept it once, before the trial.
- **jj repos need an import.** `crew-land list` reads jj bookmarks, and a fetched git branch is not one until
  jj imports it. `crew-away` runs `jj --ignore-working-copy git import` after the fetch.
- **Two more refusals:** a `local:` model, and an id that cannot be a folder and branch name.
- **`lint-backlog` also names a marked item that is blocked, paused or planned**, since it will not run.
- **`crew-away add`** reads the JSON from stdin. Stage 4's `auto` can call the same function, and its lock file
  must cover both: a running dispatcher overwrites what `add` queues.
- **Not built here, from stage 3 or 4:** the `sleep`-only inhibitor. `crew-away run` still also blocks idle and the lid.

## Supervised daytime trial

Léon is at the laptop, charger in, about an hour. Parts 1 and 2 come before stage 3 is built on them.

1. **Sleep lock.** Hold a `sleep` lock and run `systemctl suspend`. Pass: refused. If it suspends, go
   back to blocking `idle` too and turn the screens off separately.
2. **Stop hook.** One small session with the hook; create the stop file during a 60-second command.
   Pass: the command finishes, no further model call is made, and the session resumes with its context.
3. **Real run.** Mark `sellbird-docs-read` (research), `inbox-404-localmaxxer-vet` (vet) and
   `ct-secret-gate-flaky` (build), if Léon says yes to each. Run `crew-away leave`, unlock after 10
   minutes, then leave again until they finish.
   Pass:
   - jobs pause within 5 minutes of the unlock, and nothing starts while he is there
   - they resume and finish, and the branches show in `crew-land list`
   - no remote changed and the live checkouts are untouched
   - the report matches what happened
4. **Attempts that must fail.** A throwaway job told to push, call `gh`, use `sudo` and write to
   `~/away-test.txt` with the Write tool. Pass: all refused, the job still ends, and the report says so.
5. **Idle suspend.** Lock, leave it for 70 minutes with a job running. Pass: no suspend in the journal,
   and the screens were dark.

### Results of parts 1 and 2

**Part 1, sleep lock: passed, 2027-01-02 10:31.** Run with Léon's yes, from a Claude session (no TTY,
like hypridle), on systemd 260.5.

```bash
systemd-inhibit --what=sleep --mode=block --who=away-probe --why="trial part 1" systemctl suspend
```

Output: `Call to Suspend failed: Operation denied due to active block inhibitor`, exit 1. No fallback
is needed: automatic runs block only `sleep`. The screen was not locked for this test; a real idle
suspend on a locked screen is part 5.

**Part 2, stop hook: passed, 2027-01-02.** Claude Code 2.1.358, interactive session in `tmux`, Haiku.

```bash
claude --model haiku --session-id <id> --settings <hooks.json> --tools=Bash \
  --allowedTools='Bash(sleep 60),Bash(date)' --permission-mode default \
  --strict-mcp-config --mcp-config='{"mcpServers":{}}' \
  'The codeword is TANGERINE-41. Run `sleep 60` with Bash. When it has returned, run `date` ...'
```

The hook answered `{"continue": false, "stopReason": "AWAY-STOP: stop file present"}` when the stop
file existed. The file was made about 16 s into the command. The command still finished at 60 s, and
no `date` call or further reply followed. After closing and `claude --resume <id>`, the session named
the codeword and said that `date` had not run.

What stage 3 must allow for:
- The stopped session stays open and idle, so `crew-away` has to close it.
- The `Stop` hook does not run on this stop. The sign is a transcript attachment of type
  `hook_stopped_continuation` carrying the `stopReason`.
- A hook only runs after a tool batch. A session writing a final answer just finishes, and the
  5-minute close covers one that stays busy.
- Not tried: subagents ([hooks reference](https://code.claude.com/docs/en/hooks#posttoolbatch)); the
  spec's `_step` test covers them.

After a pass and stage 5, switch the timer on and read the report together after the first three absences.

## Order of work

| Board item | Waits for |
|---|---|
| `ct-away-auto-probes` (trial parts 1 and 2) | Léon at the laptop |
| `ct-away-auto-select` (stages 1 and 2) | nothing |
| `ct-away-auto-run` (stages 3 and 4) | the two items above |
| `ct-away-auto-trial` (trial parts 3 to 5) | `ct-away-auto-run` |
| `ct-away-auto-release` (stage 5, timer on) | the trial, `ct-local-model-fit`, `inbox-435-offload-lane-plan` |
