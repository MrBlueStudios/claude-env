#!/usr/bin/env python3
"""brain-graph — read the project-brain vault, write the data the Brain HUD draws.

Reads every *.md in the vault (read-only; the vault's own CLAUDE.md says who writes what) and
writes ONE file, graph-data.js (`window.BRAIN = {...}`), next to brain-hud.html. A <script src>
is used instead of fetch() because Firefox blocks fetch on file://.

Left out on purpose: Keep/ (a one-off import, some notes hold secrets: never quote or link them),
hidden folders (.obsidian, .trash), and notes nothing links to (the vault's graph hides orphans
too; they are only counted). Guides/ (161 notes) collapses into one cluster node.

Usage: brain-graph [--vault DIR] [--out DIR] [--now YYYY-MM-DD]
Prints the file:// URL of the page on stdout; everything else goes to stderr.
"""

import argparse
import json
import os
import posixpath
import re
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import unquote

HOME = Path.home()
DEFAULT_VAULT = Path(os.environ.get("CMODE_VAULT", HOME / "project-brain"))
OBSIDIAN_CONF = (
    Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "obsidian/obsidian.json"
)
# Where the page and its vendored script live: the Nix wrapper sets it, a checkout uses ./hud.
ASSETS = Path(
    os.environ.get("BRAIN_HUD_ASSETS", Path(__file__).resolve().parent / "hud")
)
ASSET_FILES = ("brain-hud.html", "force-graph.min.js", "LICENSE", "THIRD-PARTY.md")

EXCLUDE = {"Keep"}  # never read, see the module docstring
COLLAPSE = {"Guides"}  # folder -> one cluster node
STALE_DAYS = 60
FRESH_DAYS = 14
NEXT_COUNT = 8
COLD_CAP_DAYS = 90  # staleness saturates here: a note cold for a year is not 4x more urgent
TODO_FILE = "Inbox/My Todos.md"
OUT_OF_PLAY = {"archived", "done", "dropped"}  # frontmatter status
NOT_NEXT_GROUPS = {"Parked", "Other people's code"}  # never suggested as "what next"
OTHER = "Other"

WIKI = re.compile(r"\[\[([^\]\n]+?)\]\]")
MDLINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.M | re.S)
INLINE = re.compile(r"`[^`\n]*`")
TODO_HEAD = re.compile(r"^##\s+(.+?)\s*$")
TODO_ITEM = re.compile(r"^\s*[-*]\s+\[( |x|X)\]")
LAST_COMMIT = re.compile(r"\*\*last commit\*\*\s+(\d{4}-\d\d-\d\d)")
H1 = re.compile(r"^# +(.+?)\s*$", re.M)
KEY = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")


def unquote_yaml(v: str) -> str:
    v = v.strip()
    if v.startswith('"') and v.endswith('"') and len(v) >= 2:
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1]
    if v.startswith("'") and v.endswith("'") and len(v) >= 2:
        return v[1:-1].replace("''", "'")
    return v


def split_frontmatter(text: str):
    """(fields, body). Top-level `key: value` and `key:` + `- item` lines only: enough for the
    vault's own properties, and a broken block costs one note its fields, not the run."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm, key = {}, None
    for line in text[3:end].splitlines():
        m = KEY.match(line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val == "":
                fm[key] = []
            elif val.startswith("[") and val.endswith("]"):
                fm[key] = [unquote_yaml(x) for x in val[1:-1].split(",") if x.strip()]
            else:
                fm[key] = unquote_yaml(val)
        elif key and isinstance(fm.get(key), list) and line.strip().startswith("- "):
            fm[key].append(unquote_yaml(line.strip()[2:]))
    return fm, text[end + 4 :]


def wiki_name(v) -> str:
    """`[[name|shown]]` or `name` -> `name`."""
    m = WIKI.search(v) if isinstance(v, str) else None
    return (m.group(1) if m else str(v or "")).split("|")[0].split("#")[0].strip()


def parse_day(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def read_vault(vault: Path):
    """[(rel, text, mtime)] for every note worth reading, sorted so the output is deterministic."""
    out = []
    for dirpath, dirnames, files in os.walk(vault):
        top = Path(dirpath).relative_to(vault).parts[:1]
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not d.startswith(".") and not (not top and d in EXCLUDE)
        )
        for f in sorted(files):
            if not f.endswith(".md"):
                continue
            p = Path(dirpath) / f
            try:
                out.append(
                    (
                        p.relative_to(vault).as_posix()[:-3],
                        p.read_text(errors="replace"),
                        p.stat().st_mtime,
                    )
                )
            except OSError:
                continue
    return sorted(out)


def vault_info(vault: Path) -> dict:
    """The name `obsidian://open?vault=` wants, and whether Obsidian knows the vault at all
    (same check as cmode.py's vault_registered: an unregistered vault makes the URI fail)."""
    try:
        conf = json.loads(OBSIDIAN_CONF.read_text())
        paths = [
            str(Path(v.get("path", "")).resolve())
            for v in (conf.get("vaults") or {}).values()
            if isinstance(v, dict)
        ]
    except (OSError, ValueError, AttributeError):
        paths = []
    return {"name": vault.name, "registered": str(vault.resolve()) in paths}


def pagerank(ids, links, d=0.85, iters=50):
    """Plain power iteration over the directed link set (no dependency). `ids` must be sorted:
    the float sums then run in one order and the result is the same on every run."""
    out = {i: [] for i in ids}
    for a, b in sorted(links):
        out[a].append(b)
    n = len(ids)
    pr = {i: 1 / n for i in ids}
    for _ in range(iters):
        sink = sum(pr[i] for i in ids if not out[i])  # notes that link nowhere share their rank
        nxt = {i: (1 - d) / n + d * sink / n for i in ids}
        for a in ids:
            for b in out[a]:
                nxt[b] += d * pr[a] / len(out[a])
        pr = nxt
    return pr


def cooling_hubs(nodes, cands, links, now):
    """The candidates that matter most (degree + PageRank over the whole graph, each scaled to
    the candidates' maximum, averaged) and have gone quiet (days since `updated`, capped)."""
    if not cands:
        return []
    pr = pagerank(sorted(n["id"] for n in nodes), links)
    maxdeg = max(n["degree"] for n in cands) or 1
    maxpr = max(pr[n["id"]] for n in cands) or 1
    ranked = []
    for n in cands:
        age = max(0, (now - date.fromisoformat(n["updated"])).days)
        importance = 0.5 * n["degree"] / maxdeg + 0.5 * pr[n["id"]] / maxpr
        ranked.append((round(importance * min(age, COLD_CAP_DAYS) / COLD_CAP_DAYS, 4), n, age))
    ranked.sort(key=lambda r: (-r[0], r[1]["id"]))
    return [
        {"id": n["id"], "title": n["title"], "project": n["project"], "group": n["group"],
         "path": n["path"], "degree": n["degree"], "age": age, "score": score}
        for score, n, age in ranked[:NEXT_COUNT]
        if score > 0
    ]


def read_todos(vault: Path):
    """{project: [open, done]} from the `## project` headings of Inbox/My Todos.md; items above
    the first heading belong to no project and are ignored."""
    try:
        lines = (vault / TODO_FILE).read_text(errors="replace").splitlines()
    except OSError:
        return {}
    out, cur, fence = {}, None, False
    for line in lines:
        if line.startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else TODO_HEAD.match(line)
        if m:
            cur = m.group(1)
        elif cur and not fence and (it := TODO_ITEM.match(line)):
            out.setdefault(cur, [0, 0])[0 if it.group(1) == " " else 1] += 1
    return out


def build(vault: Path, now: date) -> dict:
    notes = {}  # rel -> dict
    by_path, by_stem, by_alias, by_name = {}, {}, {}, {}
    for rel, text, mtime in read_vault(vault):
        fm, body = split_frontmatter(text)
        h1 = H1.search(body)
        stem = rel.rsplit("/", 1)[-1]
        folder = rel.split("/", 1)[0] if "/" in rel else ""
        notes[rel] = {
            "rel": rel,
            "fm": fm,
            "text": text[: len(text) - len(body)] + INLINE.sub("", FENCE.sub("", body)),
            "body": body,
            "mtime": mtime,
            "stem": stem,
            "h1": h1.group(1) if h1 else "",
            "folder": folder if folder in COLLAPSE else "",
        }
        by_path[rel.lower()] = rel
        by_stem.setdefault(stem.lower(), rel)
        if fm.get("type") == "project" and fm.get("name"):
            by_name.setdefault(str(fm["name"]).lower(), rel)
        for a in fm.get("aliases") or []:
            by_alias.setdefault(str(a).lower(), rel)

    def resolve(target: str):
        t = target.strip().lower().removesuffix(".md")
        if not t:
            return None
        if "/" in t and t in by_path:
            return by_path[t]
        return by_path.get(t) if "/" in t else by_stem.get(t) or by_alias.get(t)

    # Which node each note stands for: guides share one cluster node.
    def node_id(rel):
        f = notes[rel]["folder"]
        return f"cluster:{f}" if f else rel

    links, unresolved, total_links = set(), 0, 0
    for rel, n in notes.items():
        seen = set()
        for raw in WIKI.findall(n["text"]):
            t = raw.split("|")[0].split("#")[0]
            if t in seen:
                continue
            seen.add(t)
            total_links += 1
            dst = resolve(t)
            if dst is None:
                unresolved += 1
            elif node_id(dst) != node_id(rel):
                links.add((node_id(rel), node_id(dst)))
        for raw in MDLINK.findall(n["text"]):
            if "://" in raw or raw.startswith(("mailto:", "#")):
                continue
            t = unquote(raw.split("#")[0])
            joined = posixpath.normpath(
                t.lstrip("/")
                if t.startswith("/")
                else posixpath.join(posixpath.dirname(rel), t)
            )
            dst = by_path.get(joined.lower().removesuffix(".md"))
            if dst and node_id(dst) != node_id(rel):
                total_links += 1
                links.add((node_id(rel), node_id(dst)))

    def title_of(n):
        fm = n["fm"]
        if fm.get("title"):
            return str(fm["title"])
        if fm.get("name"):
            return str(fm["name"])
        if "source" in fm:  # a mirrored doc: its H1 is usually just "README"
            return n["stem"]
        return n["h1"] or n["stem"]

    def kind_of(n):
        t = n["fm"].get("type")
        if t in ("project", "group", "index"):
            return t
        return "doc" if "source" in n["fm"] else "note"

    def updated_of(n):
        fm = n["fm"]
        d = parse_day(fm.get("updated"))
        if d is None:
            m = LAST_COMMIT.search(n["body"])
            d = parse_day(m.group(1)) if m else None
        if d is None and fm.get("source"):
            try:
                d = date.fromtimestamp(os.stat(fm["source"]).st_mtime)
            except (OSError, ValueError):
                d = None
        return d or date.fromtimestamp(n["mtime"])

    group_of = {}
    for rel, n in notes.items():
        if n["folder"]:
            group_of[rel] = n["folder"]
        elif kind_of(n) == "group":
            group_of[rel] = title_of(n)
        elif n["fm"].get("group"):
            group_of[rel] = str(n["fm"]["group"])
    for rel, n in notes.items():  # docs follow their project note
        if rel not in group_of:
            p = resolve(wiki_name(n["fm"].get("project")))
            group_of[rel] = group_of.get(p, OTHER) if p else OTHER

    # One graph node per note, one for each collapsed folder.
    nodes = {}
    for rel, n in notes.items():
        nid = node_id(rel)
        day = updated_of(n)
        if n["folder"]:
            c = nodes.setdefault(
                nid,
                {
                    "id": nid,
                    "title": n["folder"],
                    "group": n["folder"],
                    "project": "",
                    "status": "",
                    "updated": "",
                    "path": n["folder"],
                    "kind": "cluster",
                    "count": 0,
                    "_day": day,
                },
            )
            c["count"] += 1
            c["_day"] = max(c["_day"], day)
            continue
        k = kind_of(n)
        nodes[nid] = {
            "id": nid,
            "title": title_of(n),
            "group": group_of[rel],
            "project": title_of(n)
            if k == "project"
            else wiki_name(n["fm"].get("project")),
            "status": str(n["fm"].get("status") or ""),
            "updated": "",
            "path": rel + ".md",
            "kind": k,
            "count": 1,
            "_day": day,
        }

    neigh = {i: set() for i in nodes}
    for a, b in links:
        neigh[a].add(b)
        neigh[b].add(a)
    keep = {i for i in nodes if neigh[i]}
    orphans = sum(nodes[i]["count"] for i in nodes if i not in keep)

    out_nodes = []
    for i in sorted(keep):
        n = nodes[i]
        n["updated"] = n.pop("_day").isoformat()
        n["degree"] = len(neigh[i])
        out_nodes.append(n)
    out_links = [
        {"source": a, "target": b} for a, b in sorted(links) if a in keep and b in keep
    ]

    counts = {}
    for n in nodes.values():
        counts[n["group"]] = counts.get(n["group"], 0) + n["count"]
    named = [
        title_of(n) for n in notes.values() if kind_of(n) == "group" and not n["folder"]
    ]
    order = sorted(set(named) | (set(counts) - {OTHER} - COLLAPSE), key=str.lower)
    order += [g for g in (OTHER, *sorted(COLLAPSE)) if g in counts]
    groups = [{"name": g, "count": counts.get(g, 0)} for g in order]

    out_links_set = {(link["source"], link["target"]) for link in out_links}
    cands = [
        n
        for n in out_nodes
        if n["kind"] in ("project", "doc", "note")
        and n["group"] not in NOT_NEXT_GROUPS
        and "archive" not in n["group"].lower()
        and n["status"].lower() not in OUT_OF_PLAY
        and not any(seg.lower() == "archive" for seg in n["path"].split("/"))
    ]

    # Open todos per project, plus notes whose frontmatter status is `blocked`.
    blocked = []
    for rel, n in notes.items():
        if str(n["fm"].get("status")).lower() == "blocked":
            k = kind_of(n)
            blocked.append(
                {"id": node_id(rel), "title": title_of(n), "path": rel + ".md",
                 "project": title_of(n) if k == "project" else wiki_name(n["fm"].get("project"))}
            )
    todos = read_todos(vault)
    names = set(todos) | {b["project"] for b in blocked if b["project"]}
    projects_open = []
    for name in sorted(names):
        o, dn = todos.get(name, [0, 0])
        target = by_name.get(name.lower()) or resolve(name)
        projects_open.append(
            {"name": name, "open": o, "done": dn,
             "blocked": sum(1 for b in blocked if b["project"] == name),
             "id": node_id(target) if target else ""}
        )
    projects_open.sort(key=lambda p: (-p["blocked"], -p["open"], p["name"].lower()))

    days = [
        ((now - updated_of(n)).days, kind_of(n), n["fm"].get("status"))
        for n in notes.values()
    ]
    projects = [d for d in days if d[1] == "project"]
    return {
        "nodes": out_nodes,
        "links": out_links,
        "groups": groups,
        "stats": {
            "notes": len(notes),
            "orphans": orphans,
            "projects": len(projects),
            "fresh_projects": sum(1 for d in projects if d[0] <= FRESH_DAYS),
            "links": total_links - unresolved,
            "unresolved": unresolved,
            "stale": sum(1 for d in days if d[0] > STALE_DAYS),
        },
        "stale_days": STALE_DAYS,
        "fresh_days": FRESH_DAYS,
        "next": cooling_hubs(out_nodes, cands, out_links_set, now),
        "todos": [p for p in projects_open if p["open"] or p["blocked"]],
    }


def js(data: dict) -> str:
    # ASCII-only JSON is valid JS (it also escapes U+2028/9); `<` is escaped so a title can never
    # close the script element or open a comment if the file is ever inlined into HTML.
    return (
        "window.BRAIN = "
        + json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace(
            "<", "\\u003c"
        )
        + ";\n"
    )


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(
        path
    )  # the page reloads this file by itself: never let it read half of one


def install_assets(out: Path) -> None:
    for name in ASSET_FILES:
        src = ASSETS / name
        if not src.is_file():
            raise FileNotFoundError(src)
        dst = out / name
        if not dst.is_file() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)


def default_out() -> Path:
    base = (
        os.environ.get("XDG_RUNTIME_DIR")
        or os.environ.get("XDG_CACHE_HOME")
        or HOME / ".cache"
    )
    return Path(base) / "brain-hud"


def main() -> int:
    ap = argparse.ArgumentParser(prog="brain-graph", description=__doc__.split("\n")[0])
    ap.add_argument("--vault", help="vault directory (default ~/project-brain)")
    ap.add_argument(
        "--out", help="output directory (default $XDG_RUNTIME_DIR/brain-hud)"
    )
    ap.add_argument("--now", help="treat this day as today (tests)")
    args = ap.parse_args()

    vault = Path(args.vault).expanduser() if args.vault else DEFAULT_VAULT
    if not vault.is_dir():
        print(f"brain-graph: no vault at {vault}; run brain-sync", file=sys.stderr)
        return 2
    now = parse_day(args.now) if args.now else date.today()
    if now is None:
        print(f"brain-graph: bad --now {args.now!r}", file=sys.stderr)
        return 2
    gen = (
        datetime.now(timezone.utc)
        if not args.now
        else datetime.fromisoformat(args.now + "T00:00:00+00:00")
    )
    data = build(vault, now)
    data["generated"] = gen.isoformat(timespec="seconds")
    data["vault"] = vault_info(vault)

    out = Path(args.out).expanduser() if args.out else default_out()
    try:
        out.mkdir(parents=True, exist_ok=True)
        install_assets(out)
        write_atomic(out / "graph-data.js", js(data))
    except OSError as exc:
        print(f"brain-graph: cannot write {out}: {exc}", file=sys.stderr)
        return 1
    s = data["stats"]
    print(
        f"brain-graph: {len(data['nodes'])} nodes, {len(data['links'])} links, "
        f"{s['orphans']} orphans left out",
        file=sys.stderr,
    )
    print((out / "brain-hud.html").resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
