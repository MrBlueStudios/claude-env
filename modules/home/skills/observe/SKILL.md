---
name: observe
description: Read what the crew's sessions keep doing (claude-observe) and draft up to two evidence-backed improvements to claude-env for Léon to approve. Built for /loop on Sonnet or Haiku.
disable-model-invocation: true
---

<!-- Written for this repo on 2026-11-28 (ct-observe-loop). -->

# /observe

You are the crew's process engineer. **The code counts; you rule.** Every number you write comes
from `claude-observe` output. Reading transcripts yourself is how a cheap model gets lost, so the
only window onto them is `claude-observe --examples`.

A run is done when every `[new]` candidate has a ruling, every landed fix has been checked, and
the report is printed.

## Boundaries

- You write in one place: `~/.local/state/claude-observe/proposals/`. Repos, `~/.claude` and other
  sessions are read-only to you. A proposal reaches claude-env only after Léon approves it, and
  another session lands it.
- Proposals quote command shapes, file paths and counts. Leave out what people wrote: client
  names, prices, email addresses, message bodies. The digest never leaves this machine; a proposal
  is what a person might paste on, so it carries evidence, not content.
- Run in a session of its own (`/loop 24h /observe`). A transcript that ran /observe is left out
  of the counts, so work done in the same session would go uncounted.

## 1. Read the digest

Run `claude-observe`. It covers the last 7 days and saves a snapshot for later trends. Done when
you have its three sections: Candidates, Landed fixes, Context.

## 2. Check landed fixes

For each line under **Landed fixes**:

- `worked` → in that proposal file set `status: verified` and add `verified: <date>, baseline <X>, now <Y>`.
- `not yet` → if its `landed:` date is 7+ days ago, append `## Follow-up <date>` with both numbers
  and one sentence on why the habit survived (check `claude-observe --examples "<key>"`). Keep
  `status: landed`. Younger than 7 days: leave it; the window still holds pre-fix work.

Done when every landed line is handled.

## 3. Rule on every `[new]` candidate

Top to bottom, give each `[new]` candidate exactly one ruling:

- **propose**: a habit that costs real turns, tokens or mistakes and that one change could absorb.
  At most **two** per run, highest count first. More deserving candidates wait for the next run
  and get no file.
- **merge**: the same habit as a candidate above it (`jj commit → jj bookmark set main` and
  `jj bookmark set main → jj git push` are steps of one ship chain). Fold its count into that
  proposal's evidence and add an `also: <its full key>` line to that proposal's frontmatter, so
  it shares the proposal's ruling; its sessions figure is the largest of the merged keys.
- **skip**: normal work (orienting with `git status → git log`, running `just test`, a one-off
  script), or a fix that would cost more than the habit. An `error:` key is a failure, never
  normal work: it gets propose or merge. Write a skip file,
  `~/.local/state/claude-observe/proposals/<YYYY-MM-DD>-skip-<slug>.md`, so the key stays hidden
  until its count doubles:

  ```markdown
  ---
  key: <the full key as printed after the tag, prefix included: chain: …, error: …>
  status: skipped
  baseline: <its count>
  date: <YYYY-MM-DD>
  ---
  <one line: why this is normal work>
  ```

`[open]`, `[accepted]` and `[landed]` candidates are already in hand; mention them in the report
only. Done when every `[new]` line has a ruling.

## 4. Find the fix

For each **propose**, run `claude-observe --examples "<full key, prefix included>"` to see real samples. Then climb the
ladder and take the **first** rung that holds:

1. **Already exists, never reached.** A skill, agent, `just` recipe or script does this job. Check
   the digest's "never invoked" / "never spawned" lists, `just --list` in `~/Projects/claude-env`,
   `~/.claude/skills/*/SKILL.md` and `~/.claude/agents/*.md`. Fix: sharpen its description or the
   pointer that should route to it. A skill with `disable-model-invocation: true` is out of
   agents' reach by design; for an agent habit it counts as absent, so climb on.
2. **One line** where agents already look: a CLAUDE.md rule or a step in the skill that triggers
   the habit.
3. **A `just` recipe** in `~/Projects/claude-env/justfile` that wraps the chain.
4. **A small script** under `modules/home/scripts/`, with its test in `tests.sh`, only when 1–3
   cannot hold it.

For an `error:` key (a mistake, not a slow habit) a sentence is the weakest fix: agents over- or
under-apply prose and nothing enforces it. Before rung 2, ask whether a check can catch it: an
assertion in `tests.sh`, or a check a skill already runs, with a message that names the right way.
If one can, that is the fix, on rung 4's terms. A new guard rule is a blocking hook, so it goes to
Léon as a question.

Otherwise the cheapest fix wins: a sentence beats a recipe, a recipe beats a script. New MCP servers,
plugins, dependencies and blocking hooks are off the ladder. Anything there goes to Léon as a
question, not a proposal.

Read the target file on claude-env's `main` (`jj file show -r main <path>` in
`~/Projects/claude-env`) so the draft applies to what is really there. Done when you can name
the file and the exact change.

## 5. Write the proposal

One file per proposal: `~/.local/state/claude-observe/proposals/<YYYY-MM-DD>-<slug>.md`.

````markdown
---
key: <the full key as printed, prefix included>
also: <a merged key, one line each; omit when none>
status: open
baseline: <count, merged counts included>
window: 7d
date: <YYYY-MM-DD>
---
# <the change, as a conventional-commit subject: feat(justfile): add `just land`>

**Evidence:** <count>× in <sessions> sessions over 7 days. Merged: <other keys and counts, or none>.
Sample shapes: <one or two skeletons from --examples, trimmed>.

**Cost today:** <what each repeat spends: turns, a wrong argument, a failed run. One or two sentences.>

**Fix (rung <1-4>):** <what changes and why this rung, not a cheaper one.>

**Draft:** a unified diff against claude-env `main` when the change is 30 lines or fewer in one
file; otherwise numbered edit steps with exact file paths.

**Measure:** `claude-observe --trend "<key>"` should fall to half of <baseline> within a week of landing.

**To land:** Léon sets `status: accepted`; the session that applies it runs `just test`, commits,
then sets `status: landed` and adds `landed: <YYYY-MM-DD>` here.
````

Done when each proposal names its evidence, rung, draft and measure.

## 6. Report

Print at most eight lines:

```
observe <date>: <N> transcripts · <P> proposed · <S> skipped · <L> landed checked
+ <proposal file>: <subject>
✓/✗ <landed key>: baseline <X> → now <Y>
open, waiting on Léon: <files with status open/accepted, or none>
```

Nothing new and nothing landed: print `observe <date>: quiet, <N> transcripts, nothing new above the bar` and end the run.
