#!/usr/bin/env python3
"""claude-observe — count what the crew's Claude sessions keep doing, so /observe can improve it.

Reads the session transcripts under ~/.claude/projects (subagents included) and prints a short
digest: repeated command chains, error classes, tool/skill/agent use, cross-session messages, and
the candidates worth a proposal. Every number comes from here; the model running /observe only
reads the digest. Each run also saves a JSON snapshot, so a landed fix can be measured later.

  claude-observe                 digest of the last 7 days (and save a snapshot)
  claude-observe --days 1        a shorter window
  claude-observe --examples KEY  up to 3 raw samples behind one key, for drafting a fix
  claude-observe --trend KEY     that key's count in every saved snapshot
  claude-observe --self-test     offline asserts

Everything stays on this machine: snapshots and proposals live in $XDG_STATE_HOME/claude-observe.
"""

import argparse
import datetime
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HOME = Path.home()
PROJECTS = Path(os.environ.get("CLAUDE_OBSERVE_PROJECTS", HOME / ".claude/projects"))
STATE = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "claude-observe"
SKILLS = HOME / ".claude/skills"
AGENTS = HOME / ".claude/agents"

# A candidate needs this much evidence: seen often, and in more than one session (or very often).
MIN_COUNT, MIN_SESSIONS, SOLO_COUNT = 5, 2, 10
# Output plumbing and look-ups: they carry no intent, so a chain skeleton leaves them out.
NOISE = set(
    "cd head tail echo grep rg cut wc sed cat ls sort uniq tr true printf awk jq fd find "
    "test xargs tee diff basename dirname date sleep mkdir column nl less "
    "for do done if then else fi while".split()
)
WORD = re.compile(r"^(?:[a-z][a-z0-9_-]*|-)$")  # a bare "-" keeps `python3 -` (stdin script)


def skeleton(cmd):
    """'jj commit -m "x" && jj bookmark set main -r @- | tail -1' -> 'jj commit → jj bookmark set main'."""
    cmd = re.sub(
        r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\1\b", " ", cmd, flags=re.S
    )  # heredoc bodies
    cmd = re.sub(
        r"'[^']*'|\"(?:\\.|[^\"\\])*\"", " ", cmd, flags=re.S
    )  # quoted strings
    cmd = re.sub(r"\d?>&?\d|\d?>\s*\S+", " ", cmd)  # redirections: 2>&1, > file
    parts = []
    for seg in re.split(r"&&|\|\||[;|\n()]", cmd):
        words = []
        for tok in seg.split():
            if not WORD.match(tok) or len(words) == 4:
                break
            words.append(tok)
        if words and words[0] not in NOISE:
            s = " ".join(words)
            if not parts or parts[-1] != s:
                parts.append(s)
    return " → ".join(parts)


def error_class(text, cmd_skel):
    t = text[:400]
    if "claude-guard" in t:
        m = re.search(r"claude-guard:\s*([^<\n]{0,60})", t)
        return "guard: " + (m.group(1).strip() if m else "?")
    if "auto mode classifier" in t:
        m = re.search(r"Reason: \[([^\]]+)\]", t)
        return "classifier: " + (m.group(1) if m else "?")
    if "String to replace not found" in t:
        return "edit: old_string not found"
    if "has not been read yet" in t or "modified since read" in t:
        return "edit: file not read, or changed since read"
    if "File does not exist" in t:
        return "read: file does not exist"
    if "exceeds maximum allowed tokens" in t:
        return "read: file too large"
    if "hadn't viewed the live version" in t:
        return "artifact: publish without read"
    m = re.match(r"Exit code (\d+)", t)
    if m:
        return f"exit {m.group(1)}: {cmd_skel or '?'}"
    words = re.findall(r"[A-Za-z]+", t)[:5]
    return "other: " + " ".join(words).lower()


def first_words(desc, n=2):
    words = [
        w.lower()
        for w in (t.strip(".,:;()") for t in (desc or "").split())
        if w and not any(c.isdigit() for c in w)
    ]
    return " ".join(words[:n]) or "?"


def iter_records(path, since):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and rec.get("timestamp", "") >= since:
                    yield rec
    except OSError:
        return


def is_observer(path):
    # shortcut: a transcript that ran /observe is skipped whole so the loop never counts its own
    # jq/grep work; a session used for real work *and* /observe loses that work too — run the
    # loop in its own session.
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return any(
                '"skill":"observe"' in ln or "claude-observe --" in ln for ln in fh
            )
    except OSError:
        return False


def collect(files, since):
    """Count every key across the transcripts. Returns (counts, sessions, samples, extra)."""
    counts, where, samples = Counter(), defaultdict(set), defaultdict(list)
    msg_lens, inbound = [], 0
    prompt_sentences = defaultdict(set)
    seen = 0

    def hit(key, sid, sample):
        counts[key] += 1
        where[key].add(sid)
        if len(samples[key]) < 3 and sample:
            samples[key].append(sample[:300])

    for path in files:
        sid = path.stem
        calls, active = {}, False
        for rec in iter_records(path, since):
            active = True
            content = (rec.get("message") or {}).get("content")
            if isinstance(content, str):
                inbound += content.count("<cross-session-message from=")
                for cmd in re.findall(r"<command-name>/([\w:-]+)</command-name>", content):
                    hit(f"skill: {cmd}", sid, None)  # a slash command Léon typed
                continue
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    name, inp = block.get("name", "?"), block.get("input") or {}
                    hit(f"tool: {name}", sid, None)
                    target = inp.get("command") or inp.get("file_path") or inp.get("path") or inp.get("url") or ""
                    calls[block.get("id")] = (skeleton(target) if name == "Bash" else name, f"{name}: {str(target)[:200]}")
                    if name == "Bash":
                        steps = calls[block.get("id")][0].split(" → ")
                        # Pairs, not whole chains: `commit → push` and `commit → push → build` are
                        # the same habit, and a whole-chain key would split it into rare variants.
                        for key in [" → ".join(steps[i : i + 2]) for i in range(len(steps) - 1)] or steps:
                            if key:
                                hit(f"chain: {key}", sid, target)
                    elif name == "Skill":
                        hit(f"skill: {inp.get('skill', '?')}", sid, None)
                    elif name == "Agent":
                        hit(
                            f"agent: {inp.get('subagent_type') or 'general-purpose'}",
                            sid,
                            None,
                        )
                        hit(
                            f"agent-task: {first_words(inp.get('description'))}",
                            sid,
                            inp.get("description"),
                        )
                        for s in set(
                            re.split(r"(?<=[.!?])\s+|\n", inp.get("prompt", ""))
                        ):
                            if len(s.strip()) > 40:
                                prompt_sentences[s.strip()[:90]].add((sid, block.get("id")))
                    elif name == "SendMessage":
                        to = str(inp.get("to", ""))
                        msg_lens.append(len(str(inp.get("message", ""))))
                        hit(
                            "message: to a peer session"
                            if not re.fullmatch(r"a[0-9a-f]{10,}", to)
                            else "message: to a subagent",
                            sid,
                            inp.get("summary"),
                        )
                elif block.get("type") == "tool_result" and block.get("is_error"):
                    text = block.get("content")
                    text = text if isinstance(text, str) else json.dumps(text)
                    skel, call = calls.get(block.get("tool_use_id"), ("?", "?"))
                    hit(f"error: {error_class(text, skel)}", sid, f"{call}  ⇒  {text[:150]}")
                elif block.get("type") == "text" and isinstance(block.get("text"), str):
                    inbound += block["text"].count("<cross-session-message from=")
        seen += active

    repeated = sorted(
        ((len(ids), s) for s, ids in prompt_sentences.items() if len(ids) >= 3),
        reverse=True,
    )
    for n, s in repeated[:10]:
        counts[f"prompt-repeat: {s}"] = n
        where[f"prompt-repeat: {s}"] = {sid for sid, _ in prompt_sentences[s]}
    extra = {
        "sessions": seen,
        "inbound_messages": inbound,
        "message_chars": sorted(msg_lens),
    }
    return counts, {k: len(v) for k, v in where.items()}, samples, extra


def ledger():
    """{key: (status, file)} from the proposal files' frontmatter."""
    out = {}
    for f in sorted((STATE / "proposals").glob("*.md")):
        head = f.read_text(errors="replace").split("\n---", 1)[0]
        key = re.search(r"^key:\s*(.+)$", head, re.M)
        status = re.search(r"^status:\s*(\S+)", head, re.M)
        baseline = re.search(r"^baseline:\s*(\d+)", head, re.M)
        # `also:` lines name keys merged into this proposal; they share its ruling.
        for also in re.findall(r"^also:\s*(.+)$", head, re.M):
            out[also.strip()] = (status.group(1) if status else "open", f.name, int(baseline.group(1)) if baseline else None)
        if key:
            out[key.group(1).strip()] = (
                status.group(1) if status else "open",
                f.name,
                int(baseline.group(1)) if baseline else None,
            )
    return out


def candidates(counts, sessions):
    """Keys that earn a proposal: repeated work, recurring errors, prompts pasted again and again."""
    out = []
    for key, n in counts.most_common():
        if key.startswith(("tool:", "skill:", "agent:", "message:")):
            continue  # context for the reader, not a pattern in itself
        if (
            key.startswith("chain: ")
            and " → " not in key
            and not key.startswith(("chain: python3 -", "chain: just "))
        ):
            if n < 3 * SOLO_COUNT:
                continue  # a single plain command (git status) is normal work unless it is extreme
        if (n >= MIN_COUNT and sessions.get(key, 0) >= MIN_SESSIONS) or n >= SOLO_COUNT:
            out.append(key)
    return out


def unused(counts, folder, prefix, suffix=""):
    names = sorted(
        p.name.removesuffix(suffix)
        for p in folder.glob(f"*{suffix}")
        if not p.name.endswith(".bak") and (suffix or (p / "SKILL.md").exists())
    )
    return [n for n in names if not counts.get(f"{prefix}{n}")]


def digest(days, save=True):
    now = datetime.datetime.now(datetime.timezone.utc)
    since = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    cutoff = now.timestamp() - days * 86400
    files = [
        f
        for f in PROJECTS.rglob("*.jsonl")
        if f.stat().st_mtime >= cutoff and not is_observer(f)
    ]
    counts, sessions, _, extra = collect(files, since)
    led = ledger()
    cands = candidates(counts, sessions)
    lens = extra["message_chars"]

    lines = [
        f"# claude-observe — last {days} day(s), {extra['sessions']} transcripts (subagents count as their own)",
        "",
    ]
    lines.append(
        "## Candidates (each needs a decision: propose / already handled / skip with reason)"
    )
    # A key Léon skipped or rejected stays quiet until it has doubled since that ruling.
    settled = {k for k, v in led.items() if v[0] in ("skipped", "rejected") and counts.get(k, 0) < 2 * (v[2] or 0)}
    if settled & set(cands):
        lines.append(f"- ({len(settled & set(cands))} skipped/rejected key(s) hidden until they double)")
    cands = [k for k in cands if k not in settled]
    for k in cands[:12]:
        st = led.get(k)
        tag = f"[{st[0]}: {st[1]}]" if st else "[new]"
        lines.append(f"- {counts[k]}× in {sessions.get(k, 0)} sessions  {tag}  {k}")
    if not cands:
        lines.append("- none above the bar (≥5× in ≥2 sessions, or ≥10×)")
    lines += ["", "## Landed fixes (did they work?)"]
    landed = [(k, v) for k, v in led.items() if v[0] == "landed"]
    for k, (_, name, base) in landed:
        now_n = counts.get(k, 0)
        verdict = (
            "?"
            if base is None
            else (
                "worked" if now_n <= base / 2 else "not yet — still ≥ half the baseline"
            )
        )
        lines.append(f"- {k}: baseline {base}, now {now_n} → {verdict}  ({name})")
    if not landed:
        lines.append("- none yet")
    lines += ["", "## Context"]
    lines.append(
        "- tools: "
        + ", ".join(
            f"{k[6:]} {n}" for k, n in counts.most_common() if k.startswith("tool: ")
        )
    )
    lines.append(
        "- skills and slash commands: "
        + (
            ", ".join(
                f"{k[7:]} {n}"
                for k, n in counts.most_common()
                if k.startswith("skill: ")
            )
            or "none"
        )
    )
    lines.append(
        "- agent types: "
        + (
            ", ".join(
                f"{k[7:]} {n}"
                for k, n in counts.most_common()
                if k.startswith("agent: ")
            )
            or "none"
        )
    )
    lines.append(
        "- personal skills never invoked: "
        + (", ".join(unused(counts, SKILLS, "skill: ")) or "none")
    )
    lines.append(
        "- custom agents never spawned: "
        + (", ".join(unused(counts, AGENTS, "agent: ", ".md")) or "none")
    )
    if lens:
        lines.append(
            f"- messages sent: {len(lens)} (median {lens[len(lens) // 2]} chars, max {lens[-1]}); cross-session messages received: {extra['inbound_messages']}"
        )
    text = "\n".join(lines)

    if save:
        (STATE / "digests").mkdir(parents=True, exist_ok=True)
        snap = STATE / "digests" / f"{now:%Y-%m-%d}.json"
        snap.write_text(
            json.dumps(
                {
                    "date": f"{now:%Y-%m-%d}",
                    "days": days,
                    "sessions": extra["sessions"],
                    "counts": dict(counts),
                    "spread": sessions,
                },
                indent=1,
            )
        )
        text += f"\n\nsnapshot: {snap}"
    return text


def examples(key, days):
    since = (
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    ).strftime("%Y-%m-%dT%H:%M:%S")
    files = [f for f in PROJECTS.rglob("*.jsonl") if not is_observer(f)]
    _, _, samples, _ = collect(files, since)
    return (
        "\n---\n".join(samples.get(key, []))
        or f"no samples for {key!r} in the last {days} day(s)"
    )


def trend(key):
    rows = []
    for f in sorted((STATE / "digests").glob("*.json")):
        d = json.loads(f.read_text())
        rows.append(
            f"{d['date']}  {d['counts'].get(key, 0):>5}  (window {d['days']}d, {d['sessions']} transcripts)"
        )
    return "\n".join(rows) or "no snapshots yet"


def self_test():
    assert (
        skeleton(
            'jj commit -m "a && b" && jj bookmark set main -r @- 2>&1 | tail -1 && jj git push -b main'
        )
        == "jj commit → jj bookmark set main → jj git push"
    )
    assert (
        skeleton(
            "cd ~/x && nix flake update claude-env 2>&1 | tail -1 && nh os build /etc/nixos"
        )
        == "nix flake update claude-env → nh os build"
    )
    assert (
        skeleton("python3 - <<'EOF'\nimport x; x.run('a | b && c')\nEOF\nls")
        == "python3 -"
    )
    assert skeleton("cd /tmp && ls | head -3") == ""
    assert (
        error_class(
            "<tool_use_error>PreToolUse:Bash hook error: claude-guard: piping a download into a shell</tool_use_error>",
            None,
        )
        == "guard: piping a download into a shell"
    )
    assert error_class("Exit code 2\nboom", "just test") == "exit 2: just test"
    assert first_words("File R5-R7 into Blitsol_Websites") == "file into"
    ts = "2099-01-01T00:00:00"
    recs = [
        {
            "timestamp": ts,
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": f"t{i}",
                        "name": "Bash",
                        "input": {
                            "command": "jj bookmark set main -r @- && jj git push -b main"
                        },
                    }
                    for i in range(3)
                ]
            },
        },
        {
            "timestamp": ts,
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t0",
                        "is_error": True,
                        "content": "Exit code 1\nx",
                    }
                ]
            },
        },
        {
            "timestamp": "2000-01-01T00:00:00",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "old",
                        "name": "Bash",
                        "input": {"command": "jj git push"},
                    }
                ]
            },
        },
    ]
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        for sid in ("s1", "s2"):
            Path(d, f"{sid}.jsonl").write_text(
                "\n".join(json.dumps(r) for r in recs) + "\nnot json\n"
            )
        counts, sessions, samples, extra = collect(
            sorted(Path(d).glob("*.jsonl")), "2050-01-01"
        )
    chain = "chain: jj bookmark set main → jj git push"
    assert counts[chain] == 6 and sessions[chain] == 2, (counts, sessions)
    assert counts["chain: jj git push"] == 0, "records before the window are skipped"
    assert counts["error: exit 1: jj bookmark set main → jj git push"] == 2
    assert len(samples[chain]) == 3 and extra["sessions"] == 2
    assert chain in candidates(counts, sessions)
    assert "tool: Bash" not in candidates(counts, sessions)
    print("self-test ok")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--examples", metavar="KEY")
    ap.add_argument("--trend", metavar="KEY")
    ap.add_argument(
        "--no-save",
        action="store_true",
        help="print the digest without saving a snapshot",
    )
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.days <= 0:
        sys.exit("claude-observe: --days must be positive")
    if a.self_test:
        self_test()
    elif a.examples:
        print(examples(a.examples, a.days))
    elif a.trend:
        print(trend(a.trend))
    else:
        print(digest(a.days, save=not a.no_save))


if __name__ == "__main__":
    main()
