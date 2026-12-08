#!/usr/bin/env python3
"""Render docs/project-state.yaml as the status or todo page the project-status and my-todo skills publish.

    state-render status docs/project-state.yaml > page.html
    state-render todo   docs/project-state.yaml [--guides DIR] [--note TEXT] > page.html
    state-render --self-test

The page is a pure function of the state file, so a refresh is one command plus one publish
instead of an agent re-writing ~12k tokens of HTML and python patches. The optional `next:` key
in the state file is the "start here" line; without it the first open item is used.
"""

import argparse
import html
import re
import sys
import textwrap
from pathlib import Path

import yaml

CSS = """
:root{--bg:#f6f7f5;--surface:#fff;--ink:#1b2321;--muted:#5d6966;--line:#dde2df;--accent:#1f6f66;--accent-bg:#e2f0ee;--warn:#a5600b;--warn-bg:#f8ecd9;--good:#2f7d4f;--good-bg:#e3f1e8;--bad:#a5301f;--bad-bg:#f6e0dc;--sans:system-ui,-apple-system,"Segoe UI",sans-serif;--mono:ui-monospace,"SFMono-Regular",Menlo,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#121715;--surface:#1a2120;--ink:#e4ebe8;--muted:#97a4a0;--line:#2b3533;--accent:#5cc2b5;--accent-bg:#183330;--warn:#f0b25a;--warn-bg:#3a2c16;--good:#6fcf92;--good-bg:#1c3226;--bad:#f09080;--bad-bg:#3a1c17}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#121715;--surface:#1a2120;--ink:#e4ebe8;--muted:#97a4a0;--line:#2b3533;--accent:#5cc2b5;--accent-bg:#183330;--warn:#f0b25a;--warn-bg:#3a2c16;--good:#6fcf92;--good-bg:#1c3226;--bad:#f09080;--bad-bg:#3a1c17}
body{background:var(--bg);color:var(--ink);font:15px/1.55 var(--sans);padding-inline:max(16px,env(safe-area-inset-left,0px));padding-block:32px 56px}
.wrap{max-width:860px;margin:0 auto;display:grid;gap:40px}
h1,h2,h3{margin:0;line-height:1.25;text-wrap:balance}h1{font-size:30px}h2{font-size:20px}h3{font-size:16px}p{margin:0}
pre{margin:6px 0;overflow-x:auto}pre code{display:block;padding:8px 10px;white-space:pre;overflow-wrap:normal}
code{font-family:var(--mono);font-size:12.5px;background:var(--accent-bg);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}
.eyebrow{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
header,section{display:grid;gap:14px}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.stat,.card{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:14px 16px;display:grid;gap:6px;align-content:start}
.stat b{font-size:24px;font-variant-numeric:tabular-nums}.stat span,.muted{color:var(--muted);font-size:13.5px}
.stat.red b{color:var(--bad)}
.first{border-left:3px solid var(--accent);padding:4px 0 4px 14px;max-width:70ch}
.chip{font:11.5px var(--mono);padding:2px 8px;border-radius:4px;background:var(--accent-bg);color:var(--accent);margin-right:6px}
.chip.blocked,.chip.paused{background:var(--warn-bg);color:var(--warn)}.chip.done{background:var(--good-bg);color:var(--good)}
.steps{margin:0;padding-left:22px;display:grid;gap:10px;max-width:72ch}
.dw span{font-size:11px;letter-spacing:.06em;text-transform:uppercase;font-weight:600;color:var(--good);background:var(--good-bg);padding:1px 6px;border-radius:4px;margin-right:4px}
.dw{color:var(--muted);font-size:13.5px}
.tablewrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--line);vertical-align:top}
ul{margin:0;padding-left:18px;display:grid;gap:8px}
footer{display:grid;gap:8px;color:var(--muted);font-size:13.5px;border-top:1px solid var(--line);padding-top:18px}
"""

STATUS_ORDER = ["done", "in_progress", "blocked", "planned", "cut"]
E = html.escape


def inline(s):
    """Escape, then turn `code` and **bold** into tags."""
    s = E(str(s))
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)


def steps(md):
    """Numbered steps of a vault guide, with '**Done when**' split into its own line."""
    items, blocks, code = [], [], None
    for line in md.splitlines():
        if code is not None and line.strip() and line[:1] not in (" ", "\t"):
            # an unclosed fence ends at the next unindented line: show its lines as before
            items[-1] += " " + " ".join(c.strip() for c in code)
            code = None
        m = re.match(r"\d+\.\s+(.*)", line)
        if code is not None:  # inside a ``` block: keep its lines, they are commands to copy
            if line.strip().startswith("```"):
                blocks.append(textwrap.dedent("\n".join(code)).strip("\n"))
                items[-1] += f" \0{len(blocks) - 1}\0 "
                code = None
            else:
                code.append(line)
        elif m:
            items.append(m.group(1))
        elif items and line[:1] in (" ", "\t") and line.strip():
            if line.strip().startswith("```"):
                code = []
            else:
                items[-1] += " " + line.strip()
    if code:  # an unclosed fence: show its lines as before rather than drop them
        items[-1] += " " + " ".join(c.strip() for c in code)
    out = []
    for it in items:
        body, _, dw = it.partition("**Done when**")
        dw_html = (
            f'<div class="dw"><span>Done when</span>{inline(dw.strip())}</div>'
            if dw
            else ""
        )
        li = f"<li>{inline(body.strip())}{dw_html}</li>"
        out.append(
            re.sub(
                r"\0(\d+)\0",
                lambda b: f"<pre><code>{E(blocks[int(b.group(1))])}</code></pre>",
                li,
            )
        )
    return f'<ol class="steps">{"".join(out)}</ol>' if out else ""


def page(title, eyebrow, header_extra, sections, footer):
    body = "".join(f"<section>{s}</section>" for s in sections if s)
    foot = "".join(f"<p>{inline(f)}</p>" for f in footer if f)
    return (
        f"<title>{E(title)}</title>\n<style>{CSS}</style>\n"
        f'<div class="wrap"><header><span class="eyebrow">{E(eyebrow)}</span><h1>{E(title)}</h1>'
        f"{header_extra}</header>{body}<footer>{foot}</footer></div>\n"
    )


def stat(n, label, cls=""):
    return (
        f'<div class="stat {cls}"><b>{E(str(n))}</b><span>{inline(label)}</span></div>'
    )


def start_here(d, fallback):
    text = d.get("next") or fallback
    return (
        f'<p class="first"><strong>Start here:</strong> {inline(text)}</p>'
        if text
        else ""
    )


def need_updated(d):
    # An unquoted date loads as datetime and breaks the shared field (see the my-todo skill).
    if not isinstance(d.get("updated"), str):
        sys.exit(
            'state-render: `updated` must be a quoted string, e.g. updated: "2026-12-01T09:45"'
        )
    return d["updated"]


def status_page(d, note=""):
    updated = need_updated(d)
    feats = d.get("features") or []
    live = [f for f in feats if f.get("status") != "cut"]
    done = [f for f in live if f.get("status") == "done"]
    blocked = [f for f in live if f.get("status") == "blocked"]
    suite = d.get("suite") or {}
    result = suite.get("result", "not_run")
    todo_next = next(
        (f for f in feats if f.get("status") in ("blocked", "in_progress")), None
    )
    fallback = todo_next and (todo_next.get("waiting_on") or todo_next.get("remaining"))
    strip = stat(
        f"{len(done)} / {len(live)}", f"features done, {len(blocked)} blocked"
    ) + stat(
        result,
        f"suite as of {suite.get('as_of', '?')}",
        "red" if result == "red" else "",
    )
    board = []
    for st in STATUS_ORDER:
        group = [f for f in feats if f.get("status") == st]
        if not group:
            continue
        cards = ""
        for f in group:
            more = "".join(
                f'<p class="muted"><strong>{k.replace("_", " ")}:</strong> {inline(f[k])}</p>'
                for k in ("remaining", "waiting_on")
                if f.get(k) and st not in ("done", "cut")
            )
            cards += (
                f'<div class="card"><h3><span class="chip {st}">{st}</span>{E(f.get("name", f.get("id", "?")))}</h3>'
                f"<p>{inline(f.get('note', ''))}</p>{more}</div>"
            )
        board.append(f"<h3>{st.replace('_', ' ')} ({len(group)})</h3>{cards}")
    goal = f"<h2>Goal</h2><p>{inline(d.get('goal', ''))}</p>" + (
        "<p class='muted'>Not goals:</p><ul>"
        + "".join(f"<li>{inline(n)}</li>" for n in d["non_goals"])
        + "</ul>"
        if d.get("non_goals")
        else ""
    )
    rows = ""
    for f in d.get("facts") or []:
        kind = f.get("source_kind", "path")
        tag = (
            ' <span class="chip paused">measured once</span>'
            if kind == "measured"
            else ""
        )
        rows += (
            f"<tr><td>{E(str(f.get('key')))}</td><td>{E(str(f.get('value')))}{tag}</td>"
            f"<td><code>{E(str(f.get('source', '')))}</code></td><td>{E(str(f.get('as_of', '')))}</td>"
            f"<td>{inline(f.get('note', ''))}</td></tr>"
        )
    facts = (
        '<h2>Facts</h2><div class="tablewrap"><table><tr><th>Fact</th><th>Value</th><th>Source</th><th>As of</th><th>Note</th></tr>'
        + rows
        + "</table></div>"
        if rows
        else ""
    )
    return page(
        d.get("project", "Project") + " status",
        f"project status · {updated}",
        f'<div class="strip">{strip}</div>' + start_here(d, fallback),
        [goal, "<h2>Feature board</h2>" + "".join(board), facts],
        [
            note,
            "Source: the project's `docs/project-state.yaml`; `measured` facts are taken on trust.",
        ],
    )


def todo_page(d, guides_dir=None, note=""):
    updated = need_updated(d)
    mine = d.get("my_todos") or []
    opened = [t for t in mine if t.get("status") == "open"]
    paused = [t for t in mine if t.get("status") == "paused"]
    claude = d.get("claude_todos") or []
    order = ["next", "later", "blocked"]
    # a status outside the my-todo contract (e.g. in_progress) still shows, under its own name
    order += sorted({str(t.get("status")) for t in claude} - {*order, "done"})
    cnt = {s: [t for t in claude if str(t.get("status")) == s] for s in order}
    qs = d.get("questions") or []
    open_q = [q for q in qs if not q.get("answer")]

    def mine_card(t):
        g = ""
        if guides_dir and t.get("guide"):
            p = Path(guides_dir) / f"{t['guide']}.md"
            g = (
                steps(p.read_text())
                if p.exists()
                else f'<p class="muted">guide missing: <code>{E(t["guide"])}</code></p>'
            )
        return (
            f'<div class="card"><h3>{inline(t.get("text", ""))}</h3>'
            f'<p class="muted">{E(t.get("owner", ""))} · {inline(t.get("why_yours", ""))}</p>{g}</div>'
        )

    queue = "<h2>Your queue</h2>" + "".join(mine_card(t) for t in opened)
    if not opened:
        queue += '<p class="muted">Nothing open.</p>'
    if paused:
        queue += "<h3>Paused by you</h3>" + "".join(mine_card(t) for t in paused)

    cq = "<h2>Claude's queue</h2>"
    for s, items in cnt.items():
        if items:
            lis = "".join(
                f"<li>{inline(t.get('text', ''))}<div class='dw'><span>Done when</span>{inline(t.get('done_when', ''))}</div></li>"
                for t in items
            )
            cq += f"<h3>{E(s)} ({len(items)})</h3><ul>{lis}</ul>"

    closed = sorted(
        (t for t in mine + claude if t.get("status") == "done"),
        key=lambda t: str(t.get("closed", "")),
        reverse=True,
    )[:10]
    done = (
        "<h2>Done</h2><ul>"
        + "".join(
            f"<li>{inline(t.get('text', ''))} <span class='muted'>{E(str(t.get('closed', '')))}</span></li>"
            for t in closed
        )
        + "</ul>"
        if closed
        else ""
    )
    qhtml = ""
    for q in open_q:
        recd = q.get("recommendation", "")
        opts = "".join(f"<li>{inline(o)}</li>" for o in q.get("options") or [])
        qhtml += (
            f'<div class="card"><h3>{inline(q.get("question", ""))}</h3><ul>{opts}</ul>'
            f'<p><span class="chip done">recommended</span>{inline(recd)}</p>'
            f'<p class="muted">Blocks {E(", ".join(q.get("blocks") or []) or "nothing")}: {inline(q.get("blocks_note", ""))}</p></div>'
        )
    questions = "<h2>Open questions</h2>" + qhtml if qhtml else ""

    first = opened[0].get("text") if opened else None
    strip = (
        stat(len(opened), f"yours open, {len(paused)} paused")
        + stat(
            sum(len(v) for v in cnt.values()),
            f"Claude's: {len(cnt['next'])} next, {len(cnt['blocked'])} blocked, {len(cnt['later'])} later"
            + "".join(f", {len(cnt[s])} {s}" for s in order[3:]),
        )
        + stat(len(open_q), "questions open")
    )
    return page(
        d.get("project", "Project") + " to-do",
        f"to-do · {updated}",
        f'<div class="strip">{strip}</div>' + start_here(d, first),
        [queue, cq, done, questions],
        [
            note,
            "State file: `docs/project-state.yaml` (claude_todos, my_todos, questions).",
        ],
    )


def self_test():
    d = {
        "project": "T <x>",
        "updated": "2026-12-01T09:00",
        "goal": "g",
        "suite": {"result": "red", "as_of": "2026-12-01"},
        "features": [
            {"id": "a", "name": "A", "status": "done", "note": "n"},
            {
                "id": "b",
                "name": "B",
                "status": "blocked",
                "note": "n",
                "remaining": "r<script>",
                "waiting_on": "Léon",
            },
            {"id": "c", "name": "C", "status": "cut", "note": "n"},
        ],
        "facts": [
            {
                "key": "k",
                "value": 1,
                "source": "s",
                "source_kind": "measured",
                "as_of": "2026-12-01",
            }
        ],
        "my_todos": [
            {
                "text": "do `it`",
                "owner": "leon",
                "status": "open",
                "why_yours": "decision",
            },
            {"text": "paused one", "owner": "leon", "status": "paused"},
        ],
        "claude_todos": [{"text": "c1", "status": "next", "done_when": "x"}],
        "questions": [
            {
                "question": "q?",
                "options": ["a", "b"],
                "recommendation": "a",
                "blocks": ["b"],
                "answer": None,
            }
        ],
    }
    s = status_page(d)
    assert "1 / 2" in s and "1 blocked" in s, "cut features stay out of the denominator"
    assert "&lt;x&gt;" in s and "<script>" not in s, "state text is escaped"
    assert "measured once" in s and 'class="stat red"' in s
    t = todo_page(d)
    assert "Paused by you" in t and "paused one" in t, "paused items stay visible"
    assert "<code>it</code>" in t and "q?" in t and "Start here" in t
    odd = todo_page({**d, "claude_todos": [{"text": "half-way", "status": "in_progress"}]})
    assert "half-way" in odd and "1 in_progress" in odd, "a status outside next/later/blocked is shown, not dropped"
    assert "Done when" in steps("1. go\n   **Done when** it works\n")
    fenced = steps("1. Run:\n   ```bash\n   cd /x &&\\\n     just test\n   ```\n   **Done when** ok\n")
    assert "<pre><code>cd /x &amp;&amp;\\\n  just test</code></pre>" in fenced, fenced
    assert "`" not in fenced, "a fenced block keeps its lines and loses its fences"
    assert "lost" in steps("1. a\n   ```\n   lost\n")
    unclosed = steps("1. a\n   ```\n   x\n2. b\n   **Done when** ok\n\n## Notes\nprose\n")
    assert unclosed.count("<li>") == 2 and "prose" not in unclosed, "an unclosed fence ends at the next unindented line"
    hostile = todo_page({**d, "claude_todos": [{"text": "t", "status": "<img src=x>"}]})
    assert "<img" not in hostile, "a status heading is escaped"
    try:
        status_page({**d, "updated": 5})
    except SystemExit:
        pass
    else:
        raise AssertionError("non-string updated must be refused")
    print("self-test ok")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("kind", nargs="?", choices=["status", "todo"])
    ap.add_argument("state", nargs="?")
    ap.add_argument("--guides", default=str(Path.home() / "project-brain/Guides"))
    ap.add_argument(
        "--note", default="", help="extra footer line, e.g. what you verified live"
    )
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not (a.kind and a.state):
        ap.error("need <status|todo> and a state file")
    d = yaml.safe_load(Path(a.state).read_text())
    sys.stdout.write(
        status_page(d, a.note) if a.kind == "status" else todo_page(d, a.guides, a.note)
    )


if __name__ == "__main__":
    main()
