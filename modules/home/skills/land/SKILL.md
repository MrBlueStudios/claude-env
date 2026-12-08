---
name: land
description: Land the away runs' auto/* branches — per repo the commits, diffstat, report line and a fresh test run, then fast-forward main and push on your yes.
disable-model-invocation: true
---
<!-- Written for this repo's crew on 2026-12-08, with crew-land (modules/home/scripts/crew-land.py). -->

# /land

The away runs leave their work on `auto/<date>-<name>` branches (jj bookmarks in colocated
repos) across `~/Projects`, `/etc/nixos` and `~/Projects/crew-vault`. This run takes every repo
with a pending branch to a **verdict**: landed, declined by Léon, or blocked with the reason. It
is done when each repo from step 1 has a verdict and the summary table is printed.

`crew-land` does the git work; its `--help` text is the reference for what each command checks.

1. **Inventory.** `crew-land list` prints one line per pending branch: repo, branch, commits
   ahead of main, `landable` or `main is not an ancestor`, and the other pending branches it
   contains. Per repo pick the **candidate**: the landable branch that contains the most others
   (landing it lands them too). A repo whose branches all say `main is not an ancestor` is
   blocked: say which branch and that it needs a rebase onto main.

2. **Evidence, per candidate.** Done when each candidate shows all four:
   - `crew-land show REPO BRANCH`: the commits, the diffstat and the report line.
   - A **fresh** test run of the branch tip in a scratch checkout under `~/.cache/auto/ws/`:
     `git -C REPO worktree add --detach ~/.cache/auto/ws/land-<repo> <BRANCH or its commit id>`,
     then the repo's own test command (its CLAUDE.md/AGENTS.md, else `just test`), through
     `nix-lane` when it builds anything, single-worker. Then `git -C REPO worktree remove` it.
     Give the pass/fail counts from this run, never ones quoted from a report.
   - Any branch in the repo the candidate does not contain, named as left out.
   - Red tests or a missing report mark the candidate **not landable**: say why, and skip to the
     next repo.

3. **Ask, one repo at a time.** "Land BRANCH on REPO main and push? (yes/no)". Only Léon's
   explicit yes for that repo lands it; a yes covers that one repo, and silence is a no.

4. **Land.** `crew-land land REPO BRANCH`. It fast-forwards only and pushes with a plain refspec;
   when it refuses (main or origin/main is not an ancestor, push rejected), report its message
   and leave the repo as it is: a rebase or merge is a new question for Léon. Branches stay in
   place after landing; deleting them is Léon's call.

5. **Summary.** One table: repo, branch, tests (counts), verdict (landed / declined / blocked +
   reason), and the commit main now points at.
