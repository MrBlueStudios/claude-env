# harness2
**Question:** What does Harness²'s Propose–Probe–Compose loop actually do, and is it worth a two-week spike to let it improve claude-env's skills?
**Answer:** No spike now. Harness² improves a harness *per task at run time*, by re-running each task about 4k times, and it deliberately does not carry the improved harness to the next task, so it never produces a better SKILL.md to commit. It also has no Claude Code executor, and its Claude improver is wired to Vertex AI billing. Borrow its two cheap ideas instead: probe a skill edit against the old version on the same input before committing it, and keep an evidence-backed lesson log. Revisit when one skill has a labelled set of about 30 cases.
**Confidence:** high on what the code and paper say, because both were read at a pinned commit; low on the demo, because it was not run here (finding 6).
**What would change our decision:**
- A skill with a labelled outcome set of 30 or more cases (for example, inbox verdicts Léon has confirmed or overridden). That makes an offline loop measurable, and the spike becomes worth its cost.
- Upstream adding a Claude Code executor, or a subscription-auth `claude_cli` channel, would remove most of the adapter work in finding 10.

## Findings

Code references are to https://github.com/google-research/harness2 at commit `6868817` (1 Nov 2026), cloned shallow into a scratch directory, vetted, and read. The package was neither installed nor run. The paper is arXiv 2610.14224, submitted 9 Oct 2026 ([abstract](https://arxiv.org/abs/2610.14224), [full text](https://arxiv.org/html/2610.14224)), read on 1 Dec 2026.

### What the loop does

1. **Two levels of recursion; model weights stay frozen.** *Task-level recursion* refines the execution harness for the current task. *Harnessing-level recursion* updates a separate improvement harness, a library of adopted harnesses plus lessons, that guides refinement on later tasks ([paper §2.1](https://arxiv.org/html/2610.14224)). The harness is eight files: system prompt, guardrails, memory, tool guidance, subagents, skills, scripts and a middleware plugin ([README](https://github.com/google-research/harness2#harness-components)).

2. **One contrastive step is Propose → Probe → Compose** ([paper §2.2.1](https://arxiv.org/html/2610.14224)).
   - **Propose:** run the current harness once as a reference. An editor then drafts two candidates: an *invariant* one, aimed at agentic faults such as planning, tool use, context or delegation, and a *domain* one, aimed at the domain's knowledge and procedures.
   - **Probe:** run each candidate on the same task under the same model and environment. The paper treats the difference between the two runs as evidence about the edit, not as proof the result is correct.
   - **Compose:** a session reads the reference, the candidates, their diffs and the runs. It merges, revises, adopts one or keeps the current harness. Each decision must cite an observation. The composed harness is then run.

3. **Scaling with k.** Parallel mode probes k invariant and k domain candidates, then makes k independent compositions. Sequential mode chains k steps. When k > 1, a blind selector picks one deliverable without seeing which harness made it ([paper §2.2.2](https://arxiv.org/html/2610.14224); `harness2/core/recursion.py:354-577`).

4. **Cost per task, read from the code.** Every mode first runs k shared reference executions (`schedule.py:673`).
   - Parallel adds 2k probes and k composed runs, so **4k executions**, plus 2k proposal, k composition, one selection and one reflection session.
   - Sequential adds three executions per round, also 4k in total.
   - At k = 1 that is 4 executions and 4–5 editor sessions on top of the task's own run. The paper's main tables use k = 1, and "+ Recursion" uses k = 5.

5. **The improved harness is not inherited.** "The next task starts from the common execution harness"; only the library of adopted trees and `EXPERIENCE.md` lessons (cue, lesson, evidence, confidence) carries forward. A lesson is kept only when an execution contrast supports it ([paper §2.3, App. D.2](https://arxiv.org/html/2610.14224)). This is the main mismatch with the idea note: the loop does not write a better skill to commit. It re-derives one per task, every time.

### The demo

6. **NOT RUN.** The plan asked for `harness2-demo` in a scratch venv under `env -i` with no keys. Claude Code's auto-mode permission classifier refused both a `uv venv` + `uv pip install` of the clone and a run straight from the clone on the system Python 3.13. The package has no runtime dependencies (`pyproject.toml`: `dependencies = []`), so the second route needed no network. Neither was retried. Léon's command to run it is in the task report.

7. **What the demo would show, from reading `harness2/demo.py` and `harness2/cli/demo.py` (UNVERIFIED by execution).**
   - **The setup:** two ledger tasks. The base script sums only positive amounts, so `ledger-1` gives `Total: 105.25` instead of `85.15`, and `ledger-2` gives `35.50` instead of `20.25`.
   - **The scripted editor:** `DemoProposer` deletes ` if amount > 0` in every proposal.
   - **The selector is an oracle.** It recomputes the true sum from the ledger and picks the candidate that prints it (`demo.py:132-141`).
   - **The upshot:** the demo exercises the real plumbing (tree writing, probes, ledger, library entries with `EXPERIENCE.md`) with real Python executions. It cannot show that the method improves anything, because the editor's fix and the selector's choice are hard-coded.
   - **Expected size:** with the defaults (`--k 2`, both modes), the code path above implies 14 executions per task (2 references, 6 parallel, 6 sequential), and 16 editor calls.

### Measured results in the paper

8. **Headline gains** are for Gemini 3.5 Flash and GLM-5 as executors under OpenCode and Codex, with Claude Opus 4.8 as editor and selector ([paper §3.1, App. D.2](https://arxiv.org/html/2610.14224)).
   - **One step (k = 1):** up to +11.5 on WorkBuddy-Bench, +4.5 on JobBench and +11.8 pp LAB partial pass rate ([abstract](https://arxiv.org/abs/2610.14224)).
   - **Recursion (k = 5):** adds 2.9–3.9, 3.0–4.2 and 2.6–6.7 on top.
   - **Same model as executor and editor:** Opus 5 still gains 3.3, 5.5 and 3.0 ([paper §4](https://arxiv.org/html/2610.14224)).

9. **Two results matter more for us than the headline.**
   - **Unguided edits hurt.** Editing the base harness directly, without reference runs, probes or library, *lowered* WorkBuddy Code from 73.4 to 63.2 and Web from 69.9 to 65.0 ([paper §4](https://arxiv.org/html/2610.14224)). Asking Claude to "improve this skill" with no side-by-side run is that unguided condition.
   - **The failure modes are ours too.** The selector chose an output scoring 55 over one scoring 95, and one wrong premise spread across every candidate ([paper App. E.6](https://arxiv.org/html/2610.14224)). The authors' own limits section says the signal "remain[s] sensitive to execution variability and shared model biases" ([App. F](https://arxiv.org/html/2610.14224)). A single run per side proves little; the GEO TODO's "N of M" rule applies here too.

### Which claude-env skills have a checkable task

10. **inbox** (`modules/home/skills/inbox/SKILL.md`) is the only candidate with a history to check against.
    - **The history:** crew-vault has 75 issues: 54 closed `skipped`, 7 closed `unsafe`, 9 open `todo`, 1 `needs-you` and 4 closed without a verdict label (`gh issue list --state all`, 1 Dec 2026).
    - **The labels behind it are thin.** Only the 17 idea notes carry a human-set status (4 dropped, 2 parked, 3 shaping, 2 doing, 6 still raw). The 54 skips were never reviewed by a person.
    - **The task is checkable:** re-run the skill on a past share and compare its score and verdict with the human outcome. The label set is too small to separate an edit's effect from run-to-run noise.

11. **my-todo and project-status are not in claude-env.** They are symlinks to `~/Projects/Claude_testing/skills/` and are kept personal on purpose (`docs/skills-inventory.md:77-78`).
    - **What can be checked:** each skill renders a state file into a page, so its only mechanical check is whether every row of `project-state.yaml` appears with the right status.
    - **Why the loop adds little:** that check is deterministic. A plain test catches those faults, and Propose–Probe–Compose has nothing to contrast.

12. **The other claude-env skills** (thermo-nuclear reviews, security-audit, legal-audit, design-review and the rest) produce judgments with no stored ground truth. They fit only the paper's "no verifier" setting, the one where its own failure analysis is weakest.

### What an OpenCode (or Claude Code) executor would need

13. **There is no Claude Code executor.** Upstream ships OpenCode and Codex executors only (README). Its OpenCode runs from a source checkout pinned at `23fb5e05`, built with Bun 1.3.11 and a compatibility patch (`dependencies/PINNED.md`). None of `opencode`, `bun` or `codex` is on this machine's PATH (1 Dec 2026).

14. **The Claude channel bills through Vertex.** The improver can use a `claude_cli` channel, but `Proposer.env()` always sets `CLAUDE_CODE_USE_VERTEX=1` and a Vertex project (`core/proposer.py:85-95`). It also runs `claude --dangerously-skip-permissions -p` (`core/proposer.py:203-212`). Using it on a subscription means a local patch that drops those four variables. Before any spike, someone must also check that the managed guard still denies under that flag.

15. **`~/projects/opencode-config` is not ours.** It is a clone of `joelhooks/opencode-config` (last commit 8 Dec 2025), Joel Hooks' swarm setup with Anthropic API model IDs. An OpenCode executor built on it would need an Anthropic API key, which breaks the crew's free-to-use rule (`research/PROGRESS.md`, "The constraint on every item").

16. **The cheapest real executor is a custom adapter, not OpenCode.**
    - **The interface is small:** about ten methods (`core/spec.py:201`), and `DemoAdapter` implements them in about 100 lines (`demo.py:43-121`).
    - **What `execute()` would do:** run `claude -p` in a temporary directory whose `.claude/` holds the candidate harness (CLAUDE.md, skills, rules).
    - **What else it needs:** a mapping from Harness²'s eight components to Claude Code's layout (systemprompt → CLAUDE.md, skills → `.claude/skills`, subagents → `.claude/agents`, plugin → hooks), plus the Vertex patch above.
    - **Estimate:** about two days of work. UNVERIFIED, because it was not built.

### Recommendation: a two-week spike?

17. **No.** The spike would cost:
    - **Build:** the adapter and the patch, about two days.
    - **Labels:** about 30 labelled inbox outcomes, which only Léon can give, about an hour.
    - **Runs:** at k = 1, about 4 executions and 4–5 editor sessions per share, so about 250 Claude sessions for 30 shares. These all draw on the subscription's usage window, and how many days of it they would take was not measured.

    It would still not answer the question the idea asks. Harness² refines per task and does not hand back a durable skill edit (finding 5). With 17 human-labelled outcomes, a few points of gain cannot be told apart from noise (findings 9–10).

18. **Borrow two ideas instead, with no new code.**
    - **Probe before committing a skill edit:** run the old and the new SKILL.md on the same two or three past inputs and compare the runs. This is the contrast the paper shows is what stops edits from hurting (finding 9).
    - **Keep an evidence-backed lesson line:** when a skill changes, record cue, lesson and evidence in the commit message or the skill's changelog. Write it only when a probe showed the difference, the same rule the paper uses for `EXPERIENCE.md`.

    Both fit the existing `writing-skills` and `writing-for-agents` workflow and cost minutes per edit.

## Not checked

- **The demo itself:** blocked by the permission classifier (finding 6).
- **Model-backed runs:** they need Vertex AI credentials and API spend, which the plan rules out.
- **The paper's appendix tables** were skimmed, not read: Table 5's component definitions and appendices E.1–E.4 on component contributions, reuse, transfer and tool-use reliability.
- **The video overview and harness2.github.io** were not watched or opened.
- **Token cost of one inbox run** was not measured, so the spike's usage-window cost is in sessions, not tokens.
