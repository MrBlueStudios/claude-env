# MCP or CLI, per common call (Context7 and Cloudflare)

**Answer:** switch two calls to a CLI: the Context7 library lookup (`ctx7 library`) and the
Cloudflare documentation search (`cf docs search`). The rest stays on MCP. Both servers stay
registered.

*Measured 2 January 2027 on one laptop, read-only, no login made. `ctx7` 0.13.4 (MIT), `cf`
1.2.0 (MIT OR Apache-2.0), `jq` (MIT), `curl` (curl licence).*

**A CLI wins** when it does the same job, returns at least 100 fewer tokens (median) and is less
than 2 s slower.

## Results

Three runs each, in run order. Tokens are the returned characters divided by 4, an estimate.

| call | MCP seconds | MCP tokens | CLI | CLI seconds | CLI tokens | CLI licence | winner |
|---|---|---|---|---|---|---|---|
| Context7 `resolve-library-id` | 1.8 / 1.8 / 2.1 | 448 / 413 / 265 | `ctx7 library --json` + `jq` | 2.8 / 2.7 / 3.0 | 212 / 177 / 140 | MIT | **CLI** |
| Context7 `query-docs` | 0.8 / 0.7 / 0.8 | 923 / 795 / 977 | `ctx7 docs` | 1.8 / 2.1 / 1.8 | 923 / 841 / 977 | MIT | MCP: same text, CLI 1 s slower |
| Cloudflare `docs` | 2.4 / 1.7 / 1.3 | 8263 / 7120 / 7217 | `cf docs search` + `jq` | 2.0 / 1.9 / 1.9 | 737 / 680 / 201 | MIT OR Apache-2.0 | **CLI** |
| Cloudflare `search`: find an endpoint | 0.4 / 0.3 / 0.3 | 268 / 182 / 271 | `cf cli search` + `jq` | 0.8 / 0.8 / 0.8 | 58 / 75 / 68 | MIT OR Apache-2.0 | MCP: the CLI gives a command name, not the API path |
| Cloudflare `search`: an endpoint's parameters | 0.3 / 0.3 / 0.3 | 271 / 65 / 54 | `cf schema` + `jq` | 0.6 / 0.6 / 1.3 | 219 / 50 / 44 | MIT OR Apache-2.0 | MCP: same content, saves under 100 |
| Cloudflare `execute`: list zones | 0.9 / 0.7 / 0.6 | 80 / 80 / 80 | `cf zones list` | not measured | not measured | MIT OR Apache-2.0 | MCP: CLI needs a login |
| Cloudflare `execute`: list DNS records | 1.1 / 1.1 / 1.0 | 251 / 251 / 251 | `cf dns records list` | not measured | not measured | MIT OR Apache-2.0 | MCP: CLI needs a login |
| Cloudflare `execute`: email routing status | 1.6 / 1.3 / 2.0 | 11 / 11 / 11 | `cf email-routing settings` | not measured | not measured | MIT OR Apache-2.0 | MCP: CLI needs a login |
| Cloudflare `execute`: GraphQL analytics | 1.2 / 1.0 / 0.9 | 176 / 176 / 176 | no command checked | not measured | not measured | MIT OR Apache-2.0 | MCP: CLI needs a login |

## What the numbers do not show

- **The docs search returns less.** `cf` gives short snippets with a URL; the MCP tool gives whole
  chunks. Two of the three queries were answered by the snippets. The third (redirect `www` to the
  apex) was not: `curl -H 'Accept: text/markdown' <url>` on the result took 0.9 s and about 1130
  tokens more (three fetches), still far under the MCP result.
- **Logins.** `cf` answers account calls with "No authentication token found", and the wrangler
  login on the test machine had expired. `wrangler` has no zone or DNS commands. The `execute`
  code already cuts its result to the wanted fields, so a CLI has little left to save there.
- **Writing the call costs more for the CLI.** The `ctx7 library` command with its `jq` filter is
  about 40 tokens longer than the MCP arguments; the saving above is about 235.
- **Cold start**, first run only: `ctx7` 2.4 s and 55 MB of npm cache, `cf` 4.5 s and 342 MB.
- **Standing cost** of the two servers' tool lists is unchanged, since both stay
  (`context-budget.md`). Agents without Bash keep the MCP route.

## How it was measured

- The calls are the ones this machine's session transcripts show most; only the names were taken.
- Context7 rows: one script timed both sides, calling `https://mcp.context7.com/mcp` directly and
  running the CLI through `npx` with a warm cache.
- Cloudflare rows: the MCP server needs the session's OAuth, so both sides are timestamps from the
  session transcript, run one after another. These include harness overhead, so compare them only
  within a row.
- Three different queries per search row, so the runs show spread between queries, not only noise.
  The account rows repeat one read.
