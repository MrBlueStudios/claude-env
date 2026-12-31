# What the AI people teach us about our own setup

Step 2 of the [people table](README.md), written 2026-12-31. Nothing in the setup was changed. The ten
tests are on the board (`docs/project-state.yaml`, ids starting with `ai-lesson-`).

**Short answer.** Our setup already matches most of what independent people agree on. The gap is proof:
we have strong rules for writing code, and few places where an agent must run the real thing before it
says "done". Six of the ten tests are about proof or measuring; the other four are about limits,
long sessions and text that goes stale.

## How to read the counts

- **One company is one voice.** Everybody at Anthropic counts once, including Thariq Shihipar and Cat Wu, whose posts
  date from their time there. The same goes for OpenAI (Lopopolo, Bolin), Thoughtworks (Böckeler, Morris) and
  HumanLayer (Horthy, Kyle).
- **Repeaters do not add a vote.** Nate Herk names Lydia Hallie, Ben AI cites Anthropic's docs. Ralph-loop authors
  (Carson, Farr) count with Geoffrey Huntley. A name-drop alone is not copying, so Ng, who names Cherny, still counts.
- **New** means shared on or after 2026-06-09, the start of Claude 5. New voices decide the ranking; old ones support it.
- **Independent** means no link in `connections.csv` that suggests copying. That file is a lower bound.
- **How well it was read:** the new pages mostly in full, the older ones by keyword, Jeff Dean's talk and the second half
  of Matt Wolfe's video also by keyword. X itself shows only the start of a post, so the three posts in the table were
  read in full elsewhere: [Cherny's thread][cht], [Ng's letter][ngl] and [swyx's article][swy]. Wolfe's video is about
  editing video and adds nothing here. Not readable: Yegge on Medium and JP Caparas, who retells Cherny.

## Ideas that several unconnected people share

| # | Idea | New voices | Older support | Us |
|---|---|---|---|---|
| 1 | Let the agent run the real thing and show the evidence | 5: [Anthropic][osv], [Luu][luu], [Huntley][hag], [Ng][ngl], [Tan][ta2] | [Hashimoto][mh], [OpenAI][oai] | partly |
| 2 | Turn a repeated mistake into a check, not a sentence | 3: [Anthropic][osv], [Huntley][han], [Tan][ta2] | [Hashimoto][mh], [OpenAI][oai], [Thoughtworks][mor] | partly |
| 3 | Test on your own tasks, many runs, before you adopt anything | 4: [Luu][luu], [Anthropic][lme], [Gebert][geb], [Shankar][sh1] | [Vercel][ver] | partly |
| 4 | Keep always-loaded instructions short and prune them often | 4: [Anthropic][thc], [Shankar][sh1], [Breunig][br2], [Ng][ng] | [HumanLayer][hl], [OpenAI][oai], [Thoughtworks][boe] | yes, still pruning |
| 5 | Use a fresh reviewer, and put a limit on the rounds | 4: [Anthropic][lun], [Gebert][geb], [Luu][luu], [Tan][tan] | [Patel][pat], [Thoughtworks][boe] | yes, but it only reads |
| 6 | Use property tests and fuzzing, not only examples | 4: [Luu][luu], [Huntley][hag], [Anthropic][osv], [Tan][ta2] | [Brooker][brk], [Stenberg][ste] | no |
| 7 | Reset the context and keep the work in files | 3: [Breunig][br1], [Sanglard][san], [Weng][wen] | [Chroma][chr], [HumanLayer][ace], [Guido][gui], [Cursor][cur] | partly |
| 8 | Give rules, patches and pages an end date | 4: [Huntley][han], [Wie][wie], [Breunig][br2], [Anthropic][osa] | none found | no |
| 9 | Remove the ability instead of asking nicely | 2: [Huntley][han], [Anthropic][hal] | [Guido][gui], [McQuaid][mcq], [Crawshaw][cra] | partly |
| 10 | Hand over the whole problem with a finish line | 3: [Shankar][sh1], [Anthropic][osg], [Dean][dea] | [OpenAI][oai] | yes |
| 11 | Write the least code that works | 2: [Gebert][geb], [Sanglard][san] | the [Karpathy rules][kar] | yes |
| 12 | Find and fix in separate passes | 2: [Huntley][hag], [Tan][tan] | none found | on the board |
| 13 | Prefer a command-line tool over an MCP server | 0 | [Steinberger][ste2], [Shankar][sh0], [Zechner][zec] | yes |

What stands out per idea:

1. **Run the real thing.** Dan Luu's agent made a convincing video of a bug that was not real, so evidence must come
   from the real environment. Anthropic keeps the checks out of reach of the change, stops after three failed rounds
   and starts a new gate in "observe" mode, where it only logs what it would have blocked. Ng's agent worked for about an
   hour alone because it kept checking its work in a browser. Tan reviews videos and screenshots instead of code, and gives
   agents a "feature map": one list of names for every feature a user sees.
2. **Mistake to check.** Wait until the mistake repeats: Anthropic wants to see it in at least two pull requests before it
   becomes a rule. [Peter Yang][yan] found the same separately: updating a skill after every chat makes it fit that one
   chat, so they look for patterns over about three weeks. Tan adds that agents copy old workarounds they find in the code.
3. **Own tasks.** Luu tested "caveman mode", which looked good after one or two runs and made no difference over many.
   Shankar's old projects double as tests for each new model.
4. **Short instructions.** Anthropic removed over 80% of Claude Code's own system prompt with no measurable loss. A study
   Osmani cites (288 runs, 17 tasks) found that agent files made no clear difference to correctness. Breunig saw a
   company whose agents got much worse; it was loading 600 skills for every engineer.
5. **Fresh reviewer.** One Anthropic pull request went through more than fifty review rounds in a night. Gebert's loop
   asks a person after round ten. Luu adds the sharpest point: making the agent **run code to test its claim** beat
   having several agents check each other, and doing both was better still.
6. **Property tests.** Luu finds more bugs with fuzzing than by asking a model, with fewer false alarms, although the
   fuzzers a model writes cover curiously little. Huntley says models are bad at writing properties, so a person should
   read the list of properties. Tan's team has started with Bombadil, which property-tests a user interface, and it has
   already caught a few bugs.
7. **Reset.** Breunig starts looking at 200,000 to 300,000 tokens and prefers a reset to compaction. Sanglard starts
   a new session per feature.
8. **End dates.** Huntley told his agent to remove temporary patches after seven days. Wie gives pages a `review_by`
   date and an end condition, but that is a 30-day trial with no verdict yet, and the page types are borrowed from
   Anthropic.
9. **Remove the ability.** Huntley builds git without force push, through a Nix overlay. Hallie's question for each rule:
   "if Claude gets this wrong once, can you take it back?" In Anthropic's own study, auto mode blocked 89% of planted
   dangerous commands and people caught about 14%.

## Where they disagree

| Question | One side | Other side | For us |
|---|---|---|---|
| Plain setup or many rules? | [Shankar][sh1] and [Cherny][bc]: close to no customising | [Sanglard][san]: a strict style file; [Vercel][ver]: an 8 KB index always loaded beat skills, 100% to 79% | Test it: `ai-lesson-setup-vs-plain` |
| One long run, or step in often? | [Shankar][sh1], [Anthropic][osg]: hand it all over | [Ng][ng]: the use of very long runs is "amplified beyond reality", and people [know things the model does not][ngl]; [Tane][tane] (old): approve the plan first | [swyx][swy] fits both: step in closer when it goes wrong, step back as models improve. No test |
| Always the smartest model? | [Goedecke][goe]: yes, often cheaper in the end | [Anthropic][lme]: a tuned smaller model passed at about a fifth of the cost, on a support task | We choose per todo; the own-task set can settle it later |
| Reset or compact? | [Breunig][br1]: reset | [Nair, Anthropic][nai]: rules survived "many compactions"; [Manus][man] (old): leave errors in view | Test it: `ai-lesson-reset-vs-compact` |
| One reviewer or many? | [Luu][luu]: several personas help | [Anthropic][lma]: a reviewer on every tool call cost 89% more and gained nothing, on a support task | Test what the reviewer may do before adding more of them |
| Does a person read the code? | [Luu][luu], [Tan][ta2], [OpenAI][oai]: mostly not, if testing is heavy | [Anthropic][lun]: by risk; [Ptacek][pta] (old): yes, if people will depend on it | By risk: money, privacy, login and deletion get a person |
| Correct in prose or in a check? | [Sanglard][san], [Ma][ma] and [Cherny in January][cht]: add it to the agent file | [Hashimoto][mh], [Huntley][han], [Tan][ta2]: make it a check | Check first; already planned |
| Worktrees or plain folders? | [McQuaid][mcq], [Kakkar][kak]: worktrees | [Steinberger][ste2] (old): same folder | We have a jj worktree rule; keep it |
| Does it cost us skill? | [Faye][fay], [Gross][gro], [Thomas][tho]: yes, and "flow" can fool you | most others do not raise it | A choice for Léon, not a setting |

## What we already do

- **Command line before MCP** (`modules/home/user-config.nix`), and 39 synced plugins off since 2026-12-31.
- **Least code:** the lazy-senior rule, which comes from Gebert's ponytail.
- **Rules come from repeated habits, not from one mistake:** `/observe` counts them over seven days.
- **Every test must be able to fail:** rule added in commit `537c2da`.
- **A finish line per task:** `done_when`, `kind`, `model` and `effort` on every board item.
- **Limits:** the guard hook, managed deny rules, auto mode, and asking before anything public or hard to undo.
- **Review with a disprove pass:** `/review` gives each serious finding to a fresh agent.
- **Memory outside the context:** the board, crew-memory, `/handoff`. State notes in crew-memory already expire.
- **Measuring before cutting:** the paired runs in [the unhobbling audit](../../docs/unhobbling-audit-2026-12-28.md).
- **Away work is fenced:** the overnight command works in its own clone (`docs/overnight-runs.md`), `crew-away` resumes
  sessions with compaction at 200,000 tokens, and away branches land through `/land` after a yes.

## What we lack

Checked in the repo and the live settings on 2026-12-31.

- **No recipe per project for starting the app and proving a change works.** No repo under `~/Projects` has its own
  `.claude/skills`. This was already found on 2026-12-19, but that report and its four todos (`ct-verify-skill-pilot`,
  `ct-remediation-lint`, `ct-doc-gardening`, `ct-proof-in-prs`) are on the unlanded branch
  `auto/2026-12-19-final-report` and never reached the board.
- **Nothing checks "done".** The only Stop hook is a notification (`~/.claude/settings.json`).
- **The disprove agent cannot run code.** `reviewer` has Read, Glob and Grep only (`~/.claude/agents/reviewer.md`),
  which is the weaker of Luu's two methods.
- **No property tests** in claude-env or crew-memory.
- **No fixed set of our own tasks.** The audit replayed one fix, and nearly every run passed, so it cannot show a
  loss in quality.
- **No end date** on CLAUDE.md lines or on the roughly 110 Claude memory files.
- **No reset habit for normal sessions.** Compaction starts at 400,000 tokens, above Breunig's warning zone.
- **The Bash sandbox is off** in normal sessions; whether it starts on NixOS is untested (`overnight-first-test-run`).
- **The guard reads the text of a command.** Force push is found by pattern, so other spellings may pass.

## The ten tests

Ranked by voices, by how large our gap is and by how cheap the test is. Each runs in a scratch clone or on a
copy, changes no setting, and ends with a yes or no. Fill in the result here.

| # | Idea | Board id | Small test | Adopt if | Result |
|---|---|---|---|---|---|
| 1 | 1 | `ai-lesson-verify-recipe` | Three planted bugs that the site's own checks miss; with and without a one-page "start it and prove it" recipe | It catches at least 2 more of 9 | |
| 2 | 3 | `ai-lesson-own-task-set` | Three past fixes replayed three times each, graded by tests the agent never sees | At least one task is failed sometimes | |
| 3 | 5 | `ai-lesson-reviewer-runs-code` | Ten findings, half of them false; one checker only reads, one may run code | It gets at least 2 more of 10 right | |
| 4 | 6 | `ai-lesson-property-tests` | One hour of property tests on writing and reading a crew-memory note | It finds one real bug that the suite misses | |
| 5 | 1, 2 | `ai-lesson-done-check-replay` | Count in old transcripts how often a session changed code and stopped without running a check | More than 10% of those sessions | |
| 6 | 9 | `ai-lesson-guard-spellings` | Feed twenty other ways to force-push to the guard, without running them | Any one gets through | |
| 7 | 7 | `ai-lesson-reset-vs-compact` | Ten questions about a long session, after compaction and after a handoff file | Handoff answers at least as many | |
| 8 | 8 | `ai-lesson-memory-expiry` | Check 30 memory files against today's repos | More than 20% are wrong | |
| 9 | 4, 8 | `ai-lesson-code-wins-line` | A CLAUDE.md that contradicts the code; ten runs with and ten without one extra line | At least 3 more of 10 follow the code and report the conflict | |
| 10 | 4 | `ai-lesson-setup-vs-plain` | The task set from test 2 with our setup and with none | Plain is as good: then propose cuts | |

- Test 9 rests on one source: Nate Herk's [video][her], which describes an October paper I did not open. The wider idea,
  that old instructions mislead agents, is shared (ideas 4 and 8).
- The pass marks are my choice. With this few runs they show a direction, not a proof.

## From test to change

One board task drives this: `setup-proof-first`. It runs a test, builds the change on a yes, and writes down a no.
Three rounds, so there is always something small to finish. A round goes on the board when the one before it closes.

| Round | Test | Change on a yes | Where |
|---|---|---|---|
| 1. Proof | `ai-lesson-done-check-replay` | A Stop hook that only logs "code changed, nothing was run"; decide on a warning after two weeks | `modules/home/hooks.nix`, `modules/home/settings.nix` |
| 1. Proof | `ai-lesson-reviewer-runs-code` | The `/review` disprove step may run code, in a scratch clone of our own repos only | `modules/home/agents.nix`, `modules/home/skills.nix` |
| 1. Proof | `ai-lesson-verify-recipe` | A verify skill in blitsol-com, then a copy for each new site | that repo's `.claude/skills/verify/SKILL.md` |
| 2. Text that goes stale | `ai-lesson-code-wins-line` | One line in the global CLAUDE.md | `modules/home/user-config.nix` |
| 2. Text that goes stale | `ai-lesson-memory-expiry` | A review date on memory files, and fix the wrong ones | the memory rule, `modules/home/user-config.nix` |
| 2. Text that goes stale | `ai-lesson-reset-vs-compact` | Hand off at about 200,000 tokens instead of compacting | `modules/home/settings.nix`, the handoff skill |
| 3. Limits and depth | `ai-lesson-guard-spellings` | Git without force push, through a Nix overlay | `modules/system/` |
| 3. Limits and depth | `ai-lesson-property-tests` | Keep the property tests in the suite | crew-memory `tools/tests.py` |
| 3. Limits and depth | `ai-lesson-own-task-set`, then `ai-lesson-setup-vs-plain` | Cut the parts of the setup that do not earn their place | `modules/home/` |

**Already on the board, so not added again:** mistake to check (`ct-observe-corrections-rung`), separate find and fix
passes (`ct-bug-list-trial`), the sandbox on NixOS (`overnight-first-test-run`), an earlier compaction point
(`ct-unhobbling-measurements`) and pruning our texts (`ct-unhobbling-text-cuts`).

**Left out on purpose:** a limit on review rounds, because `/review` does one pass and does not loop; personas, because
one reviewer that can run code comes first; new orchestration tools, because no new voice shows a gain on a setup our size.

[osv]: https://claude.dev/blog/how-the-claude-code-team-thinks-about-verification/
[osa]: https://addyosmani.com/blog/audit-your-agent-files/
[osg]: https://claude.dev/blog/getting-the-most-out-of-opus-5-6/
[thc]: https://claude.dev/blog/the-new-rules-of-context-engineering-for-claude-5-generation-models/
[lme]: https://claude.dev/blog/automating-eval-design-and-hillclimbing/
[lma]: https://claude.dev/blog/unhobbling-agent-harnesses/
[lun]: https://claude.dev/blog/solving-code-review-at-anthropic/
[hal]: https://claude.dev/blog/rethinking-claude-code-best-practices/
[nai]: https://claude.dev/blog/chaos-loop-claude-docs-launch/
[bc]: https://howborisusesclaudecode.com/
[cht]: https://threadreaderapp.com/thread/2007179832300581177.html
[swy]: https://latent.space/p/loopcraft/
[yan]: https://www.youtube.com/watch?v=pvl3z_GyU2Y
[dea]: https://www.youtube.com/watch?v=CxXgV54KzpQ
[luu]: https://danluu.com/ai-coding/
[hag]: https://ghuntley.com/agony/
[han]: https://ghuntley.com/answer/
[ng]: https://www.deeplearning.ai/the-batch/issue-369
[ngl]: https://www.deeplearning.ai/the-batch/issue-359
[tan]: https://www.youtube.com/watch?v=MN9dGgmLyso
[ta2]: https://www.youtube.com/watch?v=O_zcc6Xl12g
[mh]: https://mitchellh.com/writing/my-ai-adoption-journey
[oai]: https://openai.com/index/harness-engineering/
[mor]: https://martinfowler.com/articles/exploring-gen-ai/humans-and-agents.html
[boe]: https://martinfowler.com/articles/exploring-gen-ai/context-engineering-coding-agents.html
[geb]: https://github.com/DietrichGebert/ponytail
[sh0]: https://blog.sshh.io/p/how-i-use-every-claude-code-feature
[sh1]: https://blog.sshh.io/p/how-i-use-ai-in-2026-coding-writing
[ver]: https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals
[br1]: https://www.dbreunig.com/2026/10/14/context-inertia.html
[br2]: https://www.dbreunig.com/2026/10/24/the-state-of-context-engineering.html
[hl]: https://www.humanlayer.dev/blog/writing-a-good-claude-md
[ace]: https://github.com/humanlayer/advanced-context-engineering-for-coding-agents/blob/main/ace-fca.md
[cur]: https://cursor.com/blog/scaling-agents
[brk]: https://brooker.co.za/blog/2025/12/16/natural-language.html
[pat]: https://arps18.github.io/posts/claude-code-mastery/
[pta]: https://fly.io/blog/youre-all-nuts/
[ste]: https://daniel.haxx.se/blog/2025/10/10/a-new-breed-of-analyzers/
[san]: https://fabiensanglard.net/agent.md/index.html
[wen]: https://lilianweng.github.io/posts/2026-07-04-harness/
[chr]: https://research.trychroma.com/context-rot
[gui]: https://github.com/trailofbits/claude-code-config
[wie]: https://brandonwie.dev/posts/artifacts-with-a-lifespan
[mcq]: https://mikemcquaid.com/sandboxed-agent-worktrees-my-coding-and-ai-setup-in-2026/
[cra]: https://crawshaw.io/blog/eight-more-months-of-agents
[kar]: https://github.com/multica-ai/andrej-karpathy-skills
[ste2]: https://steipete.me/posts/just-talk-to-it
[zec]: https://mariozechner.at/posts/2025-11-30-pi-coding-agent/
[tane]: https://boristane.com/blog/how-i-use-claude-code/
[goe]: https://seangoedecke.com/just-pick-the-smarter-model/
[man]: https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus
[ma]: https://ericmjl.github.io/blog/2025/10/4/how-to-teach-your-coding-agent-with-agentsmd/
[kak]: https://neilkakkar.com/productive-with-claude-code.html
[fay]: https://larsfaye.com/articles/agentic-coding-is-a-trap
[gro]: https://htmx.org/essays/yes-and/
[tho]: https://www.fast.ai/posts/2026-01-28-dark-flow/
[her]: https://www.youtube.com/watch?v=hdFfDdPXRVk
