# ai-setups-of-top-engineers
**Question:** How do Lauren Tan (@poteto) and senior engineers at Anthropic, OpenAI, Google and SpaceX/xAI set up and improve their AI coding agents, and what should claude-env take from it?
**Answer:** All three sources that publish specifics (Lauren Tan, OpenAI's Codex team, Anthropic's Claude Code team) put the same thing first: **give the agent a way to prove its own work**, and fix repeated mistakes in the environment (code shape, lint, tests) before prose. claude-env's rules layer already matches them: lazy-senior, grilling, own-words and the cross-repo interface rule. The gap is the verification environment. No project has its own verification skill, our lint messages don't tell the agent the fix, and nothing gardens stale docs.
**Confidence:** high for the OpenAI post (read first-hand) and pstack's contents (read from the repo). Medium for Lauren Tan's and Boris Cherny's practices (from talk and thread write-ups, not the talks themselves). Low for Google and SpaceX/xAI, which publish almost nothing concrete.
**What would change our decision:**
- A pilot verification skill (todo `ai-lesson-verify-recipe`) that costs more session time than it saves on its first five changes would argue against adding more of them.
- A first-hand Google or SpaceX/xAI engineering write-up.

Researched 2026-12-19, prompted by the 2026-12-19 inbox check of an x.com/poteto share.

## Findings

### Lauren Tan (principal engineer, Grok Bot, SpaceXSI; ex-Cursor, ex-Meta React, ex-Netflix)

1. **Verification before anything else.** Her first skill at Cursor, `control-glass`, lets the agent drive the dev build, read the accessibility tree, and take screenshots and profiles. pstack's `create-verification-skill` generates one per project: a small CLI with `--dry-run`, JSON output and error messages that name the next step, maintained daily by `maintain-verification-skill`. "A passing build is not proof." ([poteto.fyi digest of her X articles](https://poteto.fyi/en/articles/), an unofficial fan site; skill names checked in [cursor/plugins/pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT, © 2026 Lauren Tan)
2. **Fix order for a repeated mistake:** code/API design, then lint rules and types, then tests, then verification, and prose (rules, skills) last. Guidance sits in lint diagnostics, where the agent meets it at the moment it breaks the rule. Her team banned about 99% of code comments. ([talk](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine); [summary](https://paulkuo.tw/en/articles/agent-mistakes-into-checks/); already filed in crew-vault `Ideas/corrections-become-checks.md` and `technical-debt-rules-for-agents.md`)
3. **Constrain the codebase.** Her internal framework "Dune" limits the shapes code can take, which she credits for letting agents merge their own PRs. (talk write-ups, UNVERIFIED against the video)
4. **One coordinator, cloud workers.** A local coordinator spawns cloud agents. More than about 10 local worktrees hits resource limits. Tickets, Slack messages and alerts start the work through Grok Bot. ([digest](https://poteto.fyi/en/articles/))
5. **Review means reviewing proof:** videos, screenshots, traces, and sometimes TLA+/Lean proofs instead of line-by-line diffs.
6. **Loop shape:** reproduce first, then fix, then verify. She keeps an append-only decision log (`show-me-your-work`) and has another model family review the workflow, and any stage may stop the line.
7. **Reported scale:** about 3,000 PRs a month for her and 11,000 for the team in October, at about 0.5% reverts, after six months spent building the environment. ([sulat.com](https://news.sulat.com/2026/11/16/lauren-tan-ai-engineer-talk/); UNVERIFIED numbers)

### OpenAI: "Harness engineering" ([openai.com/index/harness-engineering](https://openai.com/index/harness-engineering/), read first-hand)

8. About 1M lines and about 1,500 PRs in five months, with no hand-written code, starting from 3 engineers.
9. **AGENTS.md is a map** of about 100 lines. `docs/` is the system of record (design docs, active and completed exec plans, a tech-debt tracker, LLM-readable references), and CI checks those docs are current and cross-linked.
10. **Custom lints whose error messages carry the fix** ("inject remediation instructions into agent context"): layering, structured logging, file-size limits.
11. **A recurring doc-gardening agent** opens PRs where docs no longer match the code. "Garbage collection" agents grade quality and open small refactor PRs, most of them auto-merged.
12. **Every worktree boots its own app** with its own logs and metrics (LogQL/PromQL), and the agent drives it through Chrome DevTools (DOM snapshots, screenshots, video).
13. **Light merge gates.** Agents review each other's PRs and flaky tests are re-run. The post says this only makes sense at high throughput.
14. The internal Codex guide (May 2026) adds: plan in Ask mode before code mode, use the task queue as a backlog, and use "best of N". ([eng-leadership summary](https://newsletter.eng-leadership.com/p/how-openais-codex-team-works-and), secondary)

### Anthropic: Boris Cherny and the Claude Code team

15. "Give Claude a way to verify its work", said to give 2–3× better quality. He uses `verify-app` and `code-simplifier` subagents and a PostToolUse formatter hook. ([Jan 2 thread](https://x.com/bcherny/status/2007179863862751572), read via search summaries)
16. He runs 5 local sessions plus 5–10 cloud sessions in parallel, each in its own checkout, and starts in plan mode. One Claude plans and a second reviews the plan as a staff engineer. ([Jan 31 team thread](https://twitter.com/bcherny/status/2017742741636321619))
17. The team shares one CLAUDE.md and adds to it in code review. Anything done daily becomes a command or skill. Safe commands are pre-allowed with `/permissions` instead of skipping permissions.
18. Anthropic's own [team report](https://www-cdn.anthropic.com/58284b19e702b49db9302d5b6f135ad8871e7658.pdf) (July 2025) says the same: auto-accept loops that write, test and iterate, frequent checkpoints, and a spec before the build.

### Google and SpaceX/xAI

19. Google: 75% of new code is AI-generated and approved by engineers, and every line is still reviewed and goes through the test pipeline (Pichai, April 2026, via [Semafor](https://www.semafor.com/article/04/24/2026/google-ceo-says-75-of-companys-new-code-is-ai-generated)). No first-hand detail on how individual engineers set up their agents. Jules shuts down on 2026-12-31 and moves into Antigravity ([aicoder.com](https://aicoder.com/news/news-20261029-google-jules-winding-down-dec-31-read-only-after-nov-11-export-antigravity)).
20. SpaceX/xAI: nothing citable beyond Lauren Tan.

## What claude-env already has

- pstack was installed and then removed on 2026-11-19: 58 skills, zero invocations across 580 transcripts (`docs/project-state.yaml`, `research/context-budget.md` finding 11). `grilling` took pstack's `interrogate`, `own-words` covers `in-your-own-words`, and lazy-senior covers the laziness protocol. **More skills is not the gap.**
- `superpowers:verification-before-completion`, `playwright-cli`, the thermo-nuclear reviews and the guard exist. But `fd` finds no project-level `.claude/skills/` in any repo under `~/Projects`, so no project has a "boot it and prove it" skill.

## Recommendations

Landed on 2027-01-02. Only the first is on the board, as `ai-lesson-verify-recipe`; the other three are ideas, not todos.

1. one verification skill for one live site, using pstack's `create-verification-skill` as the template (MIT, credit it in a NOTICE).
2. Turn the repeated corrections from `corrections-become-checks` into checks whose message names the fix.
3. A doc-gardening routine that compares project-state.yaml and READMEs against the code and opens fix PRs.
4. A rule that a UI change's PR carries screenshots or a short video from the verification skill.
