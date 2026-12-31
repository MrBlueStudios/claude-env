# AI people and their setups

Collected 2026-12-31 for claude-env todo `ai-people-table` (source note: crew-vault
`Ideas/ai-people-and-their-setups.md`). Step 2 is `ai-people-learn-from-table`.

## What is in here

The two CSV files are kept out of this public repo, because they list named people and their connections.

| File | Content |
|---|---|
| `people.csv` | 204 rows, **159 people**. One row per person per shared setup or idea. |
| `connections.csv` | 558 links between people in the table, each with a source. |

The bar was 100 people. **137** have at least one own piece where they are the lead or sole
author (or the speaker or interview subject). Of the other 22, 20 appear only as co-author
(their idea line starts with "Co-author") and two only with a summary: Shreya Shankar (from
Hamel Husain's post) and Gergely Orosz (a report on another team). Without all 22 the bar is
still met.

### `people.csv` columns

- `occupation`, `employer`, `role_source`: the page the employer comes from.
  `employer_seen_on_source=yes` means the employer's name appears on that page. It is not proof
  that the job is current.
- `tool`, `idea` (one line), `link`, `source_type` (`own` or `summary by someone else`).
- `date_shared`, `date_basis`, `age_days` (counted to 2026-12-31).
- `model_era`: `old (before Claude 5)` when shared before 2026-06-09, the date of
  [Claude Fable 5](https://www.anthropic.com/news/claude-fable-5-mythos-5). It goes by date
  only, also for rows about other vendors' tools.
- `link_checked`: the day the link was opened.

### `connections.csv` relations

| relation | count | meaning |
|---|---|---|
| same employer | 430 | both list the same current employer; `source` is one or both role pages |
| names | 89 | `person_a`'s page names `person_b` (direction matters) |
| co-authored | 30 | same byline |
| interviewed | 4 | `person_a` interviewed `person_b` |
| former same employer | 3 | |
| co-founders, works with | 1 each | |

103 people have at least one link, 56 have none.

## Read this before learning from it

- **One voice, many rows.** 29 people are at Anthropic, and 430 of the links are
  same-employer pairs, mostly theirs. Count them as one voice.
- **Most of it is old.** 148 of 204 rows predate Claude 5. Only 40 people have anything from the
  Claude 5 era, and 13 of those 40 are at Anthropic. Weigh newer advice on that smaller set.
- **Most named by others:** Simon Willison, Boris Cherny, Andrej Karpathy, Peter Steinberger.
- **Employers moved.** Cat Wu and Thariq Shihipar went from Anthropic to OpenAI
  ([source](https://news.sulat.com/2026/11/26/thariq-shihipar-openai/)). Karpathy
  ([source](https://techcrunch.com/2026/05/19/openai-co-founder-andrej-karpathy-joins-anthropics-pre-training-team/))
  and Addy Osmani ([source](https://addyosmani.com/bio/)) joined Anthropic. Nathan Lambert now
  runs Trillium Labs ([source](https://www.interconnects.ai/about)) and Boris Tane Polylane
  ([source](https://boristane.com/)).

## The starting names from the Google chat

- All 20 "said to have shared a setup" are in the table with an opened source.
- Of the "no setup named" group, in: Nate Herk, Ethan Mollick, David Sparks, Allie K. Miller,
  Jeff Dean, Andrew Ng.
- Left out: Cassie Kozyrkov (one joint search found no setup); Yann LeCun and Demis Hassabis
  (one joint search, nothing first-hand about their own workflow); Geoffrey Hinton, Yoshua
  Bengio, Fei-Fei Li, Sam Altman, Dario Amodei, Jensen Huang, Ilya Sutskever (**not searched**).
- From our own notes, Lauren Tan, Matt Pocock, Addy Osmani, Karpathy, Ben AI, Nate Herk,
  Matt Wolfe, Lance Martin and kepano are all in.

## Gaps

- **Not every item per person.** Most people have one row, the busiest a handful. It is a
  sample of each person's setups and ideas, not a complete list.
- **Idea lines are short and partly checked.** They come from the opening of each page plus
  keyword checks against the full text, not from reading every page or video to the end.
  Open the link before acting on a line.
- **X posts** show only their first few hundred characters. The three in the table were later read in full elsewhere; the
  links are in [lessons.md](lessons.md).
- **33 people have `unknown` employer**: no page opened here stated one.
- **Occupation** is a short description. It is not always the person's own job title.
- **Dates.** For a repo or gist the date is when it was first created; the content may be much
  newer. Two antirez dates are worked out from "529 days ago" and "354 days ago" on the page.
  `date_basis` says how each date was found.
- **Connections are a lower bound.** "Names" comes from scanning only the pages in this table
  for full names and handles. Shared history that no opened page states is missing.
- **Who is missing.** Found through the starting names, our notes, Hacker News, web search and
  blog feeds, so it leans to English-language software developers who use Claude Code. Few
  non-developers, few Codex, Cursor or Gemini-first users, no Dutch-language sources.
- **Chat-cited pages** `ai2mastery.com` "Top 20" and brandonwie.dev "Claude Code Expert
  Workflows" were not used as evidence. Brandon Wie appears with a post of their own.
