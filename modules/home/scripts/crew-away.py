#!/usr/bin/env python3
"""Run a queue of Claude Code sessions while nobody is at the laptop.

    crew-away run --week-ceiling PCT [--session-ceiling PCT] [--max N] [--floor MB] [--peak MB] [--dir DIR]
    cmode unattended --json | crew-away add [--dir DIR]   # queue the board items marked `unattended: true`
    crew-away tail NAME|SESSION-ID [N]     # the last N messages of a job's transcript
    crew-away --self-test                  # offline asserts, every side effect faked

DIR (default ~/.cache/auto) is the coordinating session's run folder: state.json (the queue, a
list of jobs: name, sid, dir, ws, model, effort, mcp, mode, status), prompts/<name>.md (each
brief; an optional prompts/<name>.resume.md is used once for the next resume), mcp-<set>.json,
and dispatch.log, which this writes. Free memory gates a start, not a count: a session starts only
while MemAvailable is at least --floor + --peak MB (default 6000 + 2000), and --max (default 6) is
only the hard upper bound. Each runs in a Kitty window on Hyprland workspace `ws`, inside
claudeaway.slice, whose total cap is MemAvailable at run start minus 4 GB (at least 6 GB); each
session's own scope is capped at 6 GB. A session that hits a
usage limit, loses the API or dies is resumed later; one that ends its last message with
RUN COMPLETE is done. Ported from the ~/.cache/auto dispatcher of 2026-12-02..08.

What the 2026-12-07 run taught, each pinned by a self-test: a job starts in its dir only where
Claude Code would trust it, else from the nearest trusted parent (or ~/Projects) with the real
path in its brief; its transcript, not state.json, decides between a fresh start and a resume; a
restart adopts live sessions; each brief gets the session's model for the commit trailer and the
~/.cache/auto/ws scratch rule; a job done within 10 minutes gets check_depth;
a done job's "Questions for Léon" go into the vault's Inbox/My Todos.md; idle, sleep and the
lid switch are inhibited until the queue is empty. Keys this adds to a job: cwd, first, check_depth.

A job from `add` (it has `args`; run folder ~/.local/state/crew-away) works in fresh clones of main
without a remote, under ~/.cache/auto/ws/<date>-<id>/, with the lock-down of `locked()`; when it is
done its auto/<date>-<id> branch is fetched into the live repo, which changes no file there. Hand-made
jobs have none of that. Design: docs/superpowers/specs/2027-01-02-auto-away-runs-design.md.
"""

import argparse
import contextlib
import datetime
import glob
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

SELF = os.path.abspath(__file__)
FINAL = "final-report"  # waits until every other job is done or failed
# Markers a parent Claude Code session leaves in the environment; a child that inherits them
# is treated as a sub-session and its transcript is not saved.
UNSET = """CLAUDE_CODE_CHILD_SESSION CLAUDE_CODE_SESSION_ID CLAUDECODE CLAUDE_CODE_CHILD_NOTES_DIR
CLAUDE_CODE_SESSION_ATTENDED CLAUDE_PID CLAUDE_CODE_MESSAGING_SOCKET CLAUDE_CODE_MESSAGING_TOKEN
CLAUDE_CODE_BRIDGE_SESSION_ID CLAUDE_EFFORT CLAUDE_CODE_ENTRYPOINT""".split()
DENY = ",".join(
    ["AskUserQuestion", "EnterPlanMode"]
    + [
        f"Bash({c}:*)"
        for c in (
            "sudo",
            "ssh",
            "nh os switch",
            "nixos-rebuild switch",
            "gh pr merge",
            "gh pr create",
            "git push --force",
            "git push -f",
            "git push",
            "jj git push",
            "gh pr",
            "gh repo",
            "hyprctl output",
            "ags",
            "systemctl suspend",
            "systemctl poweroff",
            "reboot",
        )
    ]
)

# What a board item may not do on top of DENY. Deny rules match the command as typed, so this stops
# mistakes, not intent; the missing remote and the managed guard stand behind it. The RTK hook
# (rtk-hook.sh) turns `git push` into `rtk git push` before the rules are matched, so each has that form too.
AWAY_DENY = ",".join(
    [DENY, "mcp__*", "Artifact", "RemoteTrigger", "SendMessage"]
    + [
        f"Bash({c})"
        for c in (
            "git -C * push",
            "git -C * push *",
            "jj -R * git push*",
            "gh:*",
            "nh:*",
            "nixos-rebuild:*",
            "wrangler:*",
            "npx wrangler:*",
            "systemctl:*",
            "hyprctl:*",
            "kitten:*",
            "npm publish:*",
            "crew-land:*",
            "crew-away:*",
        )
    ]
)
AWAY_DENY += "," + ",".join(x.replace("(", "(rtk ") for x in AWAY_DENY.split(",") if x.startswith("Bash("))
# Run in the window's shell just before claude, because that shell's bashrc may export keys too. The
# plan's own sign-in stays: without it the session could only run on a key.
NO_KEYS = "unset SSH_AUTH_SOCK $(compgen -e | grep -E '(KEY|TOKEN|SECRET|PASSWORD)$' | grep -vx CLAUDE_CODE_OAUTH_TOKEN); "
# The rules of the 2026-12-19 run's header, for one board item. {clones} is one line per repo.
AWAY_BRIEF = """You are one session of an automatic away run. Léon is not at the laptop: nobody can answer, approve or type a password.

Your task is board item `{id}` of {project}. Your job folder is {folder}, the only place where you write. It holds fresh git clones of `main`, without a remote, each on your branch `{branch}`:
{clones}
Wherever the task names one of those live checkouts, or a path in one, use the clone. Read the CLAUDE.md or AGENTS.md of a clone before you change anything in it. Live checkouts, the vault and the rest of the home folder are for reading only. If the result belongs in a repo that is not cloned here, put it in your last message.

## Rules
- **Never wait for an answer.** Where a skill or habit says to ask, take the choice that is easiest to undo, name it in your last message and carry on. If there is none, leave that part and go on with the next.
- **Not yours to do:** sudo, system switches, ssh, deploys, DNS; pushing, pull requests or anything else on GitHub; mail, messages, posts, sign-ups, logins, purchases; reading secrets (.env, /run/agenix, password stores); deleting branches or data; editing the vault, My Todos included.
- **A refusal is final.** If a permission rule, the guard or auto mode refuses something, do not work around it. Note it and move on. Read public pages with `curl`; `gh` is off.
- **Secrets:** never print or log one. Name the file, line and kind, and mask the value.
- **Git:** plain git on your branch in each clone; no `jj git init`, no new remote. Stage by exact path. Conventional commits.
- **Proof:** a test for every behaviour you change, the repo's tests before each commit, never a red commit. Read your own final diff once.
- **Memory:** this laptop has crashed from parallel jobs. One Nix job at a time, always as `nix-lane <command>`; test suites with one worker; stop servers and browsers when you are done; pause while `grep MemAvailable /proc/meminfo` is under 6 GB.
- **Disk and GPU:** no download over 500 MB, no large compile, no image, audio or video generation, no render.
- **Live desktop:** never test on it, and restart no user service.
- **Subagents:** at most one at a time, with an explicit `model`. Check its diff yourself.
- **Licences:** only tools that are free and allow commercial use. State each licence you rely on.

## Finish
Commit everything you want to keep on your branch: only that branch is brought back, uncommitted files are not. Your last message is the report: what is done and the command that proves it, what failed or was skipped, and the choices you made. Put questions only Léon can answer as a list under a heading "Questions for Léon", or leave the heading out. End that message with the line RUN COMPLETE.

# Task
"""


def slice_limits(avail):
    """claudeaway.slice limits, all sessions together: MemAvailable (MiB) at run start minus 4 GB, at least 6 GB.

    shortcut: avail ignores what sessions adopted from an earlier run already hold, so a restart
    gets a smaller cap; add the slice's own memory.current if that bites.
    """
    top = max(avail - 4096, 6144)
    return [f"MemoryHigh={top - 2048}M", f"MemoryMax={top}M", "MemorySwapMax=3G"]


SCOPE = "-p MemoryHigh=4G -p MemoryMax=6G -p MemorySwapMax=1G -p OOMPolicy=continue"  # each one
CONT = "Continue your run from where it stopped ({why}). Check your branch and files first; every rule of your brief still holds. End with RUN COMPLETE."
# shortcut: the aliases resolve to these on 2026-12-31; update the table when a new model ships.
MODELS = {
    "opus": "Opus 5.6",
    "sonnet": "Sonnet 5.6",
    "haiku": "Haiku 5.5",
    "fable": "Fable 5.2",
}
QUICK = 600  # a job done sooner than this is flagged "check depth"


def model_name(m):
    """'sonnet' -> 'Sonnet 5.6', 'claude-opus-5-5' -> 'Opus 5.5', for the commit trailer."""
    f = re.fullmatch(r"claude-([a-z]+)-(\d+)(-\d+)?", m)
    return MODELS.get(m) or (f"{f[1].title()} {f[2]}{(f[3] or '').replace('-', '.')}" if f else m)


def launch_dir(d, trusted, is_git_root, fallback):
    """Where Claude Code starts d without a trust prompt, or None.

    Claude Code (2.1.329) walks up from its cwd for an accepted trust dialog but stops at the
    git root. So d itself when it or a parent up to its git root is trusted; else the nearest
    trusted parent above that; else fallback when it is trusted."""
    p, own = os.path.normpath(d), True
    while True:
        if p in trusted:
            return d if own else p
        own = own and not is_git_root(p)
        if os.path.dirname(p) == p:
            return fallback if fallback in trusted else None
        p = os.path.dirname(p)


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()[:19]


def epoch(s):
    return (
        datetime.datetime.fromisoformat(s)
        .replace(tzinfo=datetime.timezone.utc)
        .timestamp()
    )


def questions(text):
    """The items under a "Questions for Léon" heading (or bold or "...:" line), one line each."""
    out, level, listed, blank = [], None, False, False
    for line in text.splitlines():
        s = line.strip()
        head = re.match(r"(#*)[\s*_]*questions for léon\b[\s*_:]*$", s, re.I)
        if level is None or head:
            level = len(head[1]) if head else level
            continue
        if re.match(r"#|---|\*\*[^*]+\*\*:?$|\W*RUN COMPLETE\W*$", s):
            break
        item = re.match(r"(?:[-*+]|\d+[.)])\s+(?:\[ \]\s+)?(.*)", line)
        if not s:
            blank = True
            continue
        if item:
            out.append(item[1].strip())
            listed = True
        elif out and line[:1].isspace():
            out[-1] += " " + s
        elif blank and listed:
            break  # prose after the list
        else:
            out.append(s)
        blank = False
    return [q for q in out if not re.match(r"\W*(none|nothing|n/a)\b\W*$", q, re.I)]


def append_todos(path, project, entries):
    """Add each (question, suffix) as a "- [ ]" line under "## project"; returns how many.

    Interface: the vault's Inbox/My Todos.md, read by cmode.py parse_todos. Lines are only
    inserted, never changed; a question already there for this session, ticked or not, is skipped.
    """
    with open(path, encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(keepends=True)
    new = [
        f"- [ ] {q}{suffix}\n"
        for q, suffix in entries
        if not any(x.rstrip().endswith(f"] {q}{suffix.rstrip()}") for x in lines)
    ]
    if not new:
        return 0
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += "\n"
    heads = [i for i, x in enumerate(lines) if re.match(r"#+\s", x)]
    start = next(
        (
            i
            for i in heads
            if (m := re.match(r"##+\s+(.*\S)", lines[i])) and m[1].lower() == project.lower()
        ),
        None,
    )
    if start is None:
        lines += ["\n", f"## {project}\n", "\n", *new]
    else:
        end = next((i for i in heads if i > start), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines[end:end] = new
    with open(path + ".n", "w", encoding="utf-8", newline="") as f:
        f.write("".join(lines))
    os.replace(path + ".n", path)
    return len(new)


def git(repo, *a):
    """(it worked, its output or its error) for one git command in repo."""
    try:
        r = subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr if r.returncode else r.stdout).strip()


def git_root(p, top):
    """The git repo p is in, looking only below top; p itself need not exist. None when there is none."""
    p = os.path.normpath(p)
    while p.startswith(top.rstrip("/") + "/") and p != top:
        if os.path.exists(os.path.join(p, ".git")):
            return p
        p = os.path.dirname(p)
    return None


def prepare(j, home, ws):
    """Make j's folder under ws: a clone of main, without a remote, on branch auto/<name>, of the repo of
    its item and of each repo its `paths` name, laid out as under ~/Projects. Returns why not, or None.

    The folder appears under its own name only when every clone is finished, so a job never starts in
    half of one; j["repos"] says it is ours."""
    folder, projects = os.path.join(ws, j["name"]), os.path.join(home, "Projects")
    if os.path.exists(folder):
        return None if j.get("repos") else f"{folder} exists and is not this job's"
    inside = j["dir"].startswith(projects + "/")
    own = git_root(j["dir"], projects if inside else os.path.dirname(j["dir"]))
    if not own:
        return f"{j['dir']} is not in a git repo"
    roots = {own}
    for p in j["paths"]:
        p = p.replace("~", home, 1) if p.startswith("~/") else p
        # as cmode reads it: in the project, else from ~/Projects; an absolute path stays as it is
        base = j["dir"] if os.path.exists(os.path.join(j["dir"], p)) else projects
        if root := git_root(os.path.join(base, p), projects):
            roots.add(root)
    part, repos = folder + ".part", []
    shutil.rmtree(part, ignore_errors=True)  # only ever this function's own unfinished work
    os.makedirs(part)
    for root in sorted(roots):  # a repo inside another one comes after it
        rel = os.path.relpath(root, projects) if root.startswith(projects + "/") else os.path.basename(root)
        dest = os.path.join(part, rel)
        main = next((b for b in ("main", "master") if git(root, "rev-parse", "--verify", "-q", f"refs/heads/{b}")[0]), None)
        ok, err = (False, "no main branch") if not main else git(root, "clone", "-q", "--single-branch", "--branch", main, root, dest)
        for step in (["remote", "remove", "origin"], ["switch", "-qc", "auto/" + j["name"]], ["rev-parse", "HEAD"]):
            ok, err = git(dest, *step) if ok else (ok, err)
        if not ok:
            shutil.rmtree(part, ignore_errors=True)
            return f"could not clone {root}: {err}"
        repos.append({"live": root, "clone": os.path.join(folder, rel), "base": err})
    os.rename(part, folder)
    j["repos"] = repos
    return None


def locked(args):
    """cmode's claude flags for an item, with the lock-down added to their --settings and deny list."""
    args = list(args)
    i = args.index("--settings") + 1
    s = json.loads(args[i])
    s["permissions"] = {"blockWritesOutsideWorkingDirectories": True, "denyInsteadOfPrompting": True}
    args[i] = json.dumps(s, separators=(",", ":"))
    return args + [f"--disallowedTools={AWAY_DENY}"]


def add_jobs(d, items, now):
    """Queue board items in run folder d, after what is there; returns how many were new.

    Interface: items is the output of `cmode unattended --json` (owner cmode.py). An item that is in the
    queue in any state is skipped, so work that waits for Léon is not redone.
    shortcut: a dispatcher running on d would overwrite this; add a lock file when `auto` starts both.
    """
    os.makedirs(os.path.join(d, "prompts"), exist_ok=True)
    state = os.path.join(d, "state.json")
    q = []
    if os.path.exists(state):
        with open(state) as f:
            q = json.load(f)
    with open(os.path.join(d, "mcp-none.json"), "w") as f:  # System.usage reads it
        json.dump({"mcpServers": {}}, f)
    before, day = len(q), datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    for it in items:
        name = f"{day}-{it['id']}"
        # the same id in two projects: the second one waits for another day's name
        if any((j.get("id"), j["dir"]) == (it["id"], it["dir"]) or j["name"] == name for j in q):
            continue
        with open(os.path.join(d, "prompts", name + ".md"), "w") as f:
            f.write(it["prompt"])
        q.append(
            {k: it[k] for k in ("id", "project", "dir", "paths", "args")}
            | {"name": name, "sid": str(uuid.uuid4()), "ws": "special:away", "status": "todo"}
            | {"model": it["args"][it["args"].index("--model") + 1]}
        )
    with open(state + ".n", "w") as f:
        json.dump(q, f, indent=1)
    os.replace(state + ".n", state)
    return len(q) - before


def parse(lines):
    """Transcript lines -> [(type, timestamp, text)] for the main thread's text messages."""
    out = []
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if (
            not isinstance(d, dict)
            or d.get("isSidechain")
            or d.get("type") not in ("user", "assistant")
        ):
            continue
        c = (d.get("message") or {}).get("content")
        t = (
            c
            if isinstance(c, str)
            else " ".join(x.get("text", "") for x in c or [] if x.get("type") == "text")
        )
        if t.strip():
            out.append((d["type"], d.get("timestamp", ""), t))
    return out


class System:
    """Everything outside the run folder: processes, transcripts, memory, usage, windows."""

    def __init__(self, home=os.path.expanduser("~")):
        self.home = home

    def now(self):
        return time.time()

    def sleep(self, s):
        time.sleep(s)

    def memory(self):
        """(MemAvailable, SwapFree) in MB."""
        m = open("/proc/meminfo").read()
        return tuple(
            int(re.search(k + r":\s+(\d+)", m)[1]) // 1024
            for k in ("MemAvailable", "SwapFree")
        )

    def sh(self, *cmd, t=60):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=t).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def usage(self, mcp_none):
        """(session %, week %) from `claude -p /usage`; None where it could not be read."""
        o = self.sh(
            "claude",
            "-p",
            "/usage",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--mcp-config=" + mcp_none,
            t=90,
        )
        m, w = (
            re.search(r"Current session: (\d+)%", o),
            re.search(r"Current week[^:]*: (\d+)%", o),
        )
        return (int(m[1]) if m else None, int(w[1]) if w else None)

    def pid(self, sid):
        for p in glob.glob("/proc/[0-9]*"):
            try:
                if (
                    open(p + "/comm").read().strip() in (".claude-wrapped", "claude")
                    and sid in open(p + "/cmdline").read()
                ):
                    return int(p[6:])
            except OSError:
                pass
        return None

    def _kitty_of(self, p):
        try:
            while p > 1:
                st = open(f"/proc/{p}/stat").read()
                if "kitty" in st[st.index("(") + 1 : st.rindex(")")]:
                    return p
                p = int(st[st.rindex(")") + 2 :].split()[1])
        except OSError:
            pass
        return None

    def stop(self, sid):
        """SIGTERM the session, wait up to 25 s, then close its Kitty window."""
        p = self.pid(sid)
        if not p:
            return
        k = self._kitty_of(p)
        os.kill(p, signal.SIGTERM)
        for _ in range(25):
            if not os.path.exists(f"/proc/{p}"):
                break
            time.sleep(1)
        if k:
            try:
                os.kill(k, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def transcript(self, sid):
        f = glob.glob(os.path.join(self.home, ".claude/projects/*/%s.jsonl" % sid))
        return max(f, key=os.path.getmtime) if f else None

    def messages(self, path):
        """The text messages in the transcript's last 600 kB, and its mtime."""
        with open(path, "rb") as h:
            h.seek(0, 2)
            h.seek(max(0, h.tell() - 600000))
            lines = h.read().decode(errors="replace").split("\n")
        return parse(lines), os.path.getmtime(path)

    def cgroup(self, pid):
        try:
            return open(f"/proc/{pid}/cgroup").read().strip()[-60:]
        except OSError:
            return "?"

    def notify(self, title, body):
        self.sh("notify-send", "-a", "Claude Code", title, body)

    def cap_slice(self, limits):
        self.sh(
            "systemctl",
            "--user",
            "set-property",
            "--runtime",
            "claudeaway.slice",
            *limits,
        )

    def open_window(self, ws, launch_file):
        """Start `crew-away _open launch_file` on Hyprland workspace ws without switching to it."""
        cmd = shlex.join([sys.executable, SELF, "_open", launch_file])
        self.sh("hyprctl", "dispatch", "exec", f"[workspace {ws} silent] {cmd}")

    def trusted_dirs(self):
        """The directories ~/.claude.json records an accepted trust dialog for."""
        try:
            with open(os.path.join(self.home, ".claude.json")) as f:
                p = json.load(f).get("projects") or {}
        except (OSError, ValueError):
            return set()
        return {
            k
            for k, v in p.items()
            if isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True
        }

    def is_git_root(self, p):
        return os.path.exists(os.path.join(p, ".git"))

    def inhibit(self):
        """Block idle, sleep and the lid switch until release(), or until this process dies."""
        try:
            return subprocess.Popen(
                [
                    "systemd-inhibit",
                    "--what=idle:sleep:handle-lid-switch",
                    "--who=crew-away",
                    "--why=Claude sessions are running",
                    "--mode=block",
                ]
                + ["tail", f"--pid={os.getpid()}", "-f", "/dev/null"]
            )
        except OSError:
            return None

    def release(self, h):
        if h:
            h.terminate()
            h.wait()


class Dispatcher:
    def __init__(
        self, d, system, max_n=6, floor=6000, peak=2000, week_ceiling=65, session_ceiling=88
    ):
        self.d, self.s, self.max_n, self.need = d, system, max_n, floor + peak
        self.week_ceiling, self.session_ceiling = week_ceiling, session_ceiling
        self.ws = os.path.join(system.home, ".cache/auto/ws")
        self.state = os.path.join(d, "state.json")
        self.q = json.load(open(self.state))
        self.usage_at, self.usage_val, self.waited = -1e9, (None, None), None

    def log(self, *a):
        with open(os.path.join(self.d, "dispatch.log"), "a") as f:
            print(
                datetime.datetime.fromtimestamp(self.s.now()).strftime("%H:%M:%S"),
                *a,
                file=f,
            )

    def save(self):
        with open(self.state + ".n", "w") as f:
            json.dump(self.q, f, indent=1)
        os.replace(self.state + ".n", self.state)

    def jobs(self, *status):
        return [j for j in self.q if j["status"] in status]

    def plan(self, j, why):
        """What to launch for j: the working directory, Claude's arguments and the prompt; or why not.

        The transcript decides: a session whose transcript exists is resumed, never started
        again with its --session-id (Claude refuses that id, and the 2026-12-07 relaunch failed
        three times); one without a transcript gets its brief, whatever the state file says."""
        n, p, d = j["name"], os.path.join(self.d, "prompts", j["name"]), os.path.normpath(j["dir"])
        if "args" in j:
            return self.plan_away(j, why)
        if d == "/tmp" or d.startswith("/tmp/"):
            return f"REFUSED {n}: its dir is under /tmp; scratch space belongs in {self.ws}"
        # A resume must start where the session began. shortcut: a job without a stored cwd (state
        # from the old dispatcher) resumes from launch_dir(dir), which is dir for every job that ever
        # got a transcript there; store cwd by hand if a job ever began elsewhere.
        cwd = j.get("cwd") if self.s.transcript(j["sid"]) else None
        cwd = cwd or launch_dir(d, self.s.trusted_dirs(), self.s.is_git_root, os.path.join(self.s.home, "Projects"))
        if not cwd:
            return f"UNTRUSTED {n}: no trust dialog accepted for {d}, a parent of it or ~/Projects"
        if not self.s.transcript(j["sid"]):
            name = model_name(j["model"])
            mode, prompt = "new", open(p + ".md").read().replace("<MODEL>", name)
            prompt += f"\n\nYour model is Claude {name}: end commit messages with `Co-Authored-By: Claude {name} <noreply@anthropic.com>`."
            prompt += f"\nScratch worktrees and workspaces go under {self.ws}/ (as {self.ws}/{n}-<repo>), never /tmp."
            if cwd != d:
                prompt += f"\nYour job's directory is {d}. This session starts in {cwd} because Claude Code has no accepted trust dialog for {d}; cd there or use absolute paths."
        else:
            mode, prompt = "resume", self.resume_prompt(p, why)
        args = ["--model", j["model"], "--effort", j["effort"], "--strict-mcp-config", f"--mcp-config={self.d}/mcp-{j['mcp']}.json", f"--disallowedTools={DENY}"]
        return {"cwd": cwd, "args": args + self.session_args(j, mode), "prompt": prompt, "mode": mode}

    def resume_prompt(self, p, why):
        if os.path.exists(p + ".resume.md"):
            return open(p + ".resume.md").read()
        return CONT.format(why=why or "it was interrupted")

    def session_args(self, j, mode):
        if mode == "new":
            return ["--session-id", j["sid"], "-n", j["name"], "--remote-control", j["name"]]
        return ["--resume", j["sid"], "--autocompact", "200000"]

    def plan_away(self, j, why):
        """plan() for a board item: it starts in its own job folder or not at all. Anywhere else, such
        as plan()'s fallback ~/Projects, the write block would leave every live checkout open."""
        n, folder = j["name"], os.path.join(self.ws, j["name"])
        if launch_dir(folder, self.s.trusted_dirs(), self.s.is_git_root, None) != folder:
            return f"UNTRUSTED {n}: start `claude` once in {self.ws} and accept its trust dialog"
        p, mode = os.path.join(self.d, "prompts", n), "resume" if self.s.transcript(j["sid"]) else "new"
        if mode == "resume":
            if not os.path.isdir(folder):
                return f"REFUSED {n}: its job folder {folder} is gone"
            prompt = self.resume_prompt(p, why)
        else:
            if no := prepare(j, self.s.home, self.ws):
                return f"REFUSED {n}: {no}"
            clones = "\n".join(f"- {r['clone']} is the clone of {r['live']}" for r in j["repos"])
            name = model_name(j["model"])
            prompt = AWAY_BRIEF.format(id=j["id"], project=j["project"], folder=folder, branch="auto/" + n, clones=clones)
            prompt += open(p + ".md").read()
            prompt += f"\n\nYour model is Claude {name}: end commit messages with `Co-Authored-By: Claude {name} <noreply@anthropic.com>`."
        return {"cwd": folder, "args": locked(j["args"]) + self.session_args(j, mode), "prompt": prompt, "mode": mode, "away": True}

    def launch(self, j, why=None):
        n = j["name"]
        if self.s.pid(j["sid"]):  # never stop a live session only to start it again
            return self.adopt()
        plan = self.plan(j, why)
        if isinstance(plan, str):
            self.log(plan)
            j["status"] = "failed"
            return self.save()
        j["t"], j["cwd"] = iso(self.s.now()), plan["cwd"]
        j.setdefault("first", j["t"])
        lf = os.path.join(self.d, "prompts", n + ".launch.json")
        with open(lf, "w") as f:
            json.dump(plan, f, indent=1)
        self.s.open_window(j["ws"], lf)
        p = None
        for _ in range(45):
            self.s.sleep(1)
            p = self.s.pid(j["sid"])
            if p:
                break
        if not p:
            self.log("FAILED to start", n)
            j["fails"] = j.get("fails", 0) + 1
            j["status"] = "failed" if j["fails"] > 2 else "todo"
            self.save()
            return
        rf = os.path.join(self.d, "prompts", n + ".resume.md")
        if plan["mode"] == "resume" and os.path.exists(rf):
            os.rename(rf, rf + ".used")
        self.s.sleep(3)
        j["started"], j["status"] = bool(self.s.transcript(j["sid"])), "running"
        self.log("LAUNCHED", n, j["model"], plan["mode"], self.s.cgroup(p), "avail", self.s.memory()[0])
        self.save()

    def adopt(self):
        """After a dispatcher restart: a live session is running, whatever its job said; a job
        marked running whose session is gone goes back to todo."""
        for j in self.jobs("todo", "running"):
            alive = self.s.pid(j["sid"])
            if alive and j["status"] == "todo":
                self.log("ADOPTED", j["name"])
                j.setdefault("first", j.get("t") or iso(self.s.now()))
                j["status"], j["t"] = "running", iso(self.s.now())
            elif not alive and j["status"] == "running":
                j["status"] = "todo"
        self.save()

    def guard(self):
        """Stop the newest session when memory runs out; True if it did."""
        run = self.jobs("running")
        a, sw = self.s.memory()
        if run and (a < 3000 or (sw < 5000 and a < 5000)):
            j = max(run, key=lambda x: x["t"])
            self.log("MEMORY GUARD: stopping", j["name"], "avail", a, "swapfree", sw)
            self.s.stop(j["sid"])
            j["status"], j["hold"] = "todo", self.s.now() + 900
            self.save()
            return True
        return False

    def ask(self, j, last):
        """Put a finished job's "Questions for Léon" (from its report, else its last message) in
        the vault's My Todos and notify once."""
        n, folder = j["name"], j.get("cwd") or j["dir"]
        try:
            with open(os.path.join(self.d, "prompts", n + ".md"), encoding="utf-8") as f:
                named = re.search(r"Report: `([^`]+)`", f.read())
        except OSError:
            named = None
        report = named[1] if named else os.path.join(self.d, "reports", n + ".md")
        report = os.path.join(j["dir"], report.replace("~", self.s.home, 1))
        try:
            with open(report, encoding="utf-8", errors="replace") as f:
                found = questions(f.read())
        except OSError:
            found = []
        found = found or questions(last)
        if not found:
            return
        # the heading cmode files this repo's items under: `project:` in its state file
        project = os.path.basename(os.path.normpath(j["dir"]))
        try:
            with open(os.path.join(j["dir"], "docs/project-state.yaml"), encoding="utf-8") as f:
                m = re.search(r"^project:[ \t]*(\S.*?)\s*$", f.read(), re.M)
            project = m[1].strip("'\"") if m else project
        except (OSError, ValueError):
            pass
        suffix = f" (`cd {shlex.quote(folder)} && claude --resume {j['sid']}`)"
        try:
            path = os.path.join(self.s.home, "project-brain/Inbox/My Todos.md")
            added = append_todos(path, project, [(q, suffix) for q in found])
        except (OSError, ValueError) as e:  # keep the questions in the log
            self.log("QUESTIONS NOT WRITTEN", n, e, suffix, found)
            self.s.notify("Questions not saved", f"{n}: see dispatch.log")
            return
        if added:
            self.log("QUESTIONS", n, added)
            self.s.notify("Questions for you", f"{n}: {added} added to My Todos")

    def bring_back(self, j):
        """Fetch a finished board item's branch from each clone into its live repo. That adds a ref and
        changes no file; without a `+` git refuses to replace a branch that is there. A jj repo also
        imports the ref, or `crew-land list` would not see it before the next jj command."""
        n, ref = j["name"], f"refs/heads/auto/{j['name']}"
        for r in j.get("repos", []):
            live, clone = r["live"], r["clone"]
            ok, tip = git(clone, "rev-parse", "--verify", ref)
            if ok and git(clone, "status", "--porcelain")[1]:
                self.log("UNCOMMITTED", n, "files left in", clone)
            if ok and tip == r["base"]:
                self.log("NO COMMITS", n, clone)
                continue
            if ok:
                quiet = ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]
                ok, tip = git(live, *quiet, "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", clone, f"{ref}:{ref}")
            if not ok:
                self.log("NOT FETCHED", n, f"git -C {shlex.quote(live)} fetch {shlex.quote(clone)} {ref}:{ref}", tip)
                self.s.notify("Away branch not fetched", f"{n}: see dispatch.log")
                continue
            if os.path.isdir(os.path.join(live, ".jj")):
                self.s.sh("jj", "-R", live, "--ignore-working-copy", "git", "import")
            self.log("FETCHED", n, "into", live)

    def check(self, j):
        """Decide what happened to one running session."""
        now, n = self.s.now(), j["name"]
        tx = self.s.transcript(j["sid"])
        m, mt = self.s.messages(tx) if tx else ([], now)
        j["started"] = bool(tx)
        new = [x for x in m if x[1][:19] >= j["t"]]
        la = next((x for x in reversed(new) if x[0] == "assistant"), None)
        if la and re.search(r"^\W*RUN COMPLETE\W*$", la[2].strip().split("\n")[-1]):
            j["status"] = "done"
            if now - epoch(j.get("first", j["t"])) < QUICK:
                j["check_depth"] = True
            self.log("DONE", n, *(["CHECK DEPTH"] if j.get("check_depth") else []))
            self.ask(j, la[2])
            self.s.stop(j["sid"])
            self.bring_back(j)
        elif la and re.search(r"hit your .{0,20}limit", la[2][:300]):
            self.log("LIMIT", n, la[2][:80].strip())
            self.s.stop(j["sid"])
            j["status"], j["why"] = "todo", "the usage limit was reset"
        elif la and "API Error" in la[2][:200] and new[-1] is la and now - mt > 90:
            self.log("APIERR", n, la[2][:80].strip())
            self.s.stop(j["sid"])
            j["status"], j["hold"], j["why"] = (
                "todo",
                now + 60,
                "the connection to the API was lost",
            )
        elif not self.s.pid(j["sid"]):
            self.log("GONE", n)
            j["errs"] = j.get("errs", 0) + 1
            j["status"], j["hold"] = "failed" if j["errs"] > 6 else "todo", now + 120
        elif not tx and now - epoch(j["t"]) > 900:
            self.log("NO TRANSCRIPT 15 min", n)
            self.s.stop(j["sid"])
            j["errs"] = j.get("errs", 0) + 1
            j["status"] = "failed" if j["errs"] > 2 else "todo"
        elif now - mt > 5400:
            self.log("STALLED 90 min", n)
            self.s.stop(j["sid"])
            j["errs"] = j.get("errs", 0) + 1
            j["status"] = "failed" if j["errs"] > 2 else "todo"
        else:
            return
        self.save()

    def may_launch(self):
        """Usage and memory allow one more session (usage is asked at most every 4 minutes)."""
        if self.s.now() - self.usage_at > 240:
            self.usage_at, self.usage_val = (
                self.s.now(),
                self.s.usage(os.path.join(self.d, "mcp-none.json")),
            )
        u, w = self.usage_val
        if u is None:
            self.log("WAIT usage unreadable (network?)")
        elif u >= self.session_ceiling or (w or 0) >= self.week_ceiling:
            if u != self.waited:
                self.log("WAIT usage", u, "week", w)
            self.waited = u
        elif self.s.memory()[0] < self.need:
            self.log("WAIT memory", self.s.memory()[0], "<", self.need)
        else:
            self.waited = None
            return True
        return False

    def step(self):
        """One pass: check every running session, then start the next job if there is room."""
        for j in self.jobs("running"):
            self.check(j)
        ready = [j for j in self.jobs("todo") if j.get("hold", 0) < self.s.now()]
        if any(j["name"] != FINAL for j in self.jobs("todo", "running")):
            ready = [j for j in ready if j["name"] != FINAL]
        if ready and len(self.jobs("running")) < self.max_n and self.may_launch():
            self.launch(ready[0], ready[0].pop("why", None))
            self.s.sleep(30)

    def run(self):
        held = self.s.inhibit()  # sleep, idle and the lid switch: only while jobs remain
        try:
            self.log("START; todo", [j["name"] for j in self.jobs("todo", "running")])
            self.adopt()
            self.s.cap_slice(slice_limits(self.s.memory()[0]))
            last = -1e9
            while self.jobs("todo", "running"):
                if self.guard():
                    self.s.sleep(20)
                    continue
                if self.s.now() - last > 60:
                    last = self.s.now()
                    self.step()
                self.s.sleep(5)
            self.log("ALL FINISHED", {j["name"]: j["status"] for j in self.q})
        finally:
            self.s.release(held)


def open_window(launch_file):
    """Inside the new window's process: a clean environment, then Kitty -> capped scope -> claude."""
    plan = json.load(open(launch_file))
    env = {k: v for k, v in os.environ.items() if k not in UNSET}
    os.chdir(plan["cwd"])
    # systemd-run sits inside kitty, because kitty moves its own child to another scope
    inner = (NO_KEYS if plan.get("away") else "") + f'systemd-run --user --scope --quiet --slice=claudeaway.slice {SCOPE} claude "$@"; exec bash -i'
    argv = [
        "kitty",
        "--start-as=normal",
        "-d",
        plan["cwd"],
        "bash",
        "-ic",
        inner,
        "_",
        *plan["args"],
        plan["prompt"],
    ]
    os.execvpe("kitty", argv, env)


def tail(d, who, n, home):
    """Print the last n messages and tool calls of a job (by name or session id)."""
    sid = next(
        (
            j["sid"]
            for j in json.load(open(os.path.join(d, "state.json")))
            if j["name"] == who
        ),
        who,
    )
    path = System(home).transcript(sid)
    if not path:
        return f"no transcript for {who}"
    out = []
    for line in open(path, errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if (
            not isinstance(d, dict)
            or d.get("isSidechain")
            or d.get("type") not in ("user", "assistant")
        ):
            continue
        ts, c = d.get("timestamp", "")[11:19], (d.get("message") or {}).get("content")
        if isinstance(c, str):
            out.append(f"{d['type'][0]} {ts} {c[:200]}")
            continue
        for x in c or []:
            if x.get("type") == "text":
                out.append(f"{d['type'][0]} {ts} {x['text'][:400]}")
            elif x.get("type") == "tool_use":
                out.append(f"T {ts} {x['name']} {json.dumps(x['input'])[:230]}")
    return "\n".join(out[-n:])


# ── self-test ─────────────────────────────────────────────────────────────────────────────────

TESTS = []


def test(f):
    TESTS.append(f)
    return f


class Fake:
    """The System above with every side effect replaced by a record."""

    def __init__(self, home="/h"):
        self.home = home
        self.t = 1_800_000_000.0
        self.mem = (12000, 8000)
        self.use = (10, 10)
        self.pids = {}  # sid -> pid of a live session
        self.tx = {}  # sid -> (messages, mtime) of an existing transcript
        self.calls = []
        self.launched = []  # every launch plan, in order
        self.starts = True  # a launched session's process appears
        self.finish = False  # a launched session says RUN COMPLETE at once
        self.trusted = {"/h/P"}  # ~/.claude.json projects with an accepted trust dialog
        self.git_roots = set()

    def trusted_dirs(self):
        return self.trusted

    def is_git_root(self, p):
        return p in self.git_roots

    def inhibit(self):
        self.calls.append(("inhibit",))
        return "lock"

    def release(self, h):
        self.calls.append(("release", h))

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def memory(self):
        return self.mem

    def usage(self, _):
        return self.use

    def pid(self, sid):
        return self.pids.get(sid)

    def stop(self, sid):
        self.calls.append(("stop", sid))
        self.pids.pop(sid, None)

    def transcript(self, sid):
        return sid if sid in self.tx else None

    def messages(self, sid):
        return self.tx[sid]

    def cgroup(self, pid):
        return "test.scope"

    def cap_slice(self, limits):
        self.calls.append(("slice", limits))

    sh = System.sh  # only bring_back's jj import, on a throwaway repo

    def notify(self, title, body):
        self.calls.append(("notify", title, body))

    def open_window(self, ws, lf):
        plan = json.load(open(lf))
        self.launched.append(plan)
        a = plan["args"]
        sid = a[a.index("--session-id" if plan["mode"] == "new" else "--resume") + 1]
        if self.starts:
            self.pids[sid] = 4242
        if self.finish:
            self.tx[sid] = ([say("RUN COMPLETE", self.t + 1)], self.t + 1)


def job(name="a", **kw):
    return {
        "name": name,
        "sid": "sid-" + name,
        "dir": "/h/P",
        "ws": 7,
        "model": "sonnet",
        "effort": "high",
        "mcp": "none",
        "mode": "new",
        "status": "todo",
        **kw,
    }


def setup(tmp, jobs, briefs=None, **kw):
    """A run folder in tmp with these jobs and a brief for each, and a Dispatcher over a Fake."""
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "prompts"))
    with open(os.path.join(tmp, "state.json"), "w") as f:
        json.dump(jobs, f)
    for j in jobs:
        with open(os.path.join(tmp, "prompts", j["name"] + ".md"), "w") as f:
            f.write((briefs or {}).get(j["name"], f"brief of {j['name']}"))
    return Dispatcher(tmp, Fake(), **kw)


def say(text, t):
    return ("assistant", iso(t), text)


def logged(D):
    return open(os.path.join(D.d, "dispatch.log")).read()


@test
def launches_new_job_with_its_brief(tmp):
    D = setup(tmp, [job()])
    D.step()
    p = D.s.launched[0]
    assert (
        p["mode"] == "new"
        and "--session-id" in p["args"]
        and p["prompt"].startswith("brief of a")
    ), p
    assert D.q[0]["status"] == "running" and "LAUNCHED a" in logged(D)


@test
def run_complete_marks_done_and_stops(tmp):
    D = setup(tmp, [job()])
    D.step()
    D.s.tx["sid-a"] = ([say("all done\nRUN COMPLETE", D.s.t + 1)], D.s.t + 1)
    D.s.t += 3600
    D.step()
    assert D.q[0]["status"] == "done" and ("stop", "sid-a") in D.s.calls


@test
def limit_goes_back_to_todo_and_resumes(tmp):
    D = setup(tmp, [job()])
    D.step()
    D.s.tx["sid-a"] = (
        [say("You've hit your 5-hour limit · resets 7:30am", D.s.t + 1)],
        D.s.t + 1,
    )
    D.s.t += 600
    D.step()
    assert D.q[0]["status"] == "running" and D.s.launched[-1]["mode"] == "resume", D.q[
        0
    ]
    assert "usage limit was reset" in D.s.launched[-1]["prompt"]


@test
def usage_ceiling_waits(tmp):
    D = setup(tmp, [job()])
    D.s.use = (90, 10)
    D.step()
    assert not D.s.launched and "WAIT usage 90" in logged(D)


@test
def low_memory_waits(tmp):
    D = setup(tmp, [job()])
    D.s.mem = (7900, 8000)
    D.step()
    assert not D.s.launched and "WAIT memory 7900 < 8000" in logged(D)


@test
def at_most_max_sessions(tmp):
    D = setup(tmp, [job("a"), job("b"), job("c")], max_n=2)
    for _ in range(3):
        D.step()
    assert [j["status"] for j in D.q] == ["running", "running", "todo"]


@test
def final_report_waits_for_the_others(tmp):
    D = setup(tmp, [job(FINAL), job("a")])
    D.step()
    assert [p["prompt"].split("\n")[0] for p in D.s.launched] == ["brief of a"]


@test
def memory_guard_stops_the_newest(tmp):
    D = setup(tmp, [job("a"), job("b")])
    D.step()
    D.s.t += 100
    D.step()
    D.s.mem = (2500, 8000)
    assert D.guard() and D.q[1]["status"] == "todo" and D.q[0]["status"] == "running"


@test
def gone_session_is_relaunched_later(tmp):
    D = setup(tmp, [job()])
    D.step()
    D.s.pids.clear()
    D.s.tx["sid-a"] = ([say("working", D.s.t)], D.s.t)
    D.step()
    assert D.q[0]["status"] == "todo" and D.q[0]["errs"] == 1 and "GONE a" in logged(D)


@test
def stalled_session_is_stopped(tmp):
    D = setup(tmp, [job()])
    D.step()
    D.s.tx["sid-a"] = ([say("working", D.s.t)], D.s.t)
    D.s.t += 5500
    D.s.use = (95, 10)  # keep it from relaunching in the same pass
    D.step()
    assert D.q[0]["status"] == "todo" and "STALLED" in logged(D)


@test
def failed_start_counts_and_gives_up(tmp):
    D = setup(tmp, [job()])
    D.s.starts = False
    for _ in range(3):
        D.step()
    assert D.q[0]["status"] == "failed" and logged(D).count("FAILED to start") == 3


@test
def resume_file_is_used_once(tmp):
    D = setup(tmp, [job(started=True)])
    D.s.tx["sid-a"] = ([], D.s.t)
    rf = os.path.join(tmp, "prompts", "a.resume.md")
    open(rf, "w").write("special resume")
    D.step()
    assert D.s.launched[0]["prompt"] == "special resume" and os.path.exists(
        rf + ".used"
    )


@test
def tail_shows_text_and_tools(tmp):
    setup(tmp, [job()])
    os.makedirs(os.path.join(tmp, ".claude/projects/x"))
    with open(os.path.join(tmp, ".claude/projects/x/sid-a.jsonl"), "w") as f:
        f.write(
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-12-08T10:00:00Z",
                    "message": {"content": "go"},
                }
            )
            + "\nnot json\n"
        )
        tool = {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}
        f.write(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": "2026-12-08T10:00:01Z",
                    "message": {"content": [{"type": "text", "text": "ok"}, tool]},
                }
            )
            + "\n"
        )
    out = tail(tmp, "a", 2, tmp)
    assert out == 'a 10:00:01 ok\nT 10:00:01 Bash {"command": "ls"}', out
    assert tail(tmp, "nobody", 2, tmp) == "no transcript for nobody"


# The failures of the 2026-12-07 run, one block each.


# 1. Folder trust: a session sat 4 h on the trust prompt. Claude Code walks up from the cwd for
#    an accepted trust dialog but stops at the git root, so ~/Projects does not cover a repo in it.
@test
def untrusted_repo_launches_from_the_trusted_parent(tmp):
    D = setup(tmp, [job(dir="/h/P/repo")])
    D.s.git_roots = {"/h/P/repo"}
    D.step()
    p = D.s.launched[0]
    assert p["cwd"] == "/h/P" and "/h/P/repo" in p["prompt"], p


@test
def trust_up_to_the_git_root_counts(tmp):
    D = setup(tmp, [job(dir="/h/P/repo/sub"), job("b", dir="/h/P/plain/dir")])
    D.s.trusted, D.s.git_roots = {"/h/P", "/h/P/repo"}, {"/h/P/repo"}
    D.step()
    D.step()
    assert [p["cwd"] for p in D.s.launched] == ["/h/P/repo/sub", "/h/P/plain/dir"], (
        D.s.launched
    )
    assert "trust" not in D.s.launched[0]["prompt"]


@test
def no_trusted_parent_falls_back_to_projects_or_refuses(tmp):
    D = setup(tmp, [job(dir="/h/.cache/auto/ws/x"), job("b", dir="/elsewhere")])
    D.s.trusted = {"/h/Projects"}
    D.step()
    assert (
        D.s.launched[0]["cwd"] == "/h/Projects"
        and "/h/.cache/auto/ws/x" in D.s.launched[0]["prompt"]
    )
    D.s.trusted = set()
    D.step()
    assert (
        len(D.s.launched) == 1
        and D.q[1]["status"] == "failed"
        and "UNTRUSTED b" in logged(D)
    )


@test
def resume_starts_where_the_session_began(tmp):
    D = setup(tmp, [job(dir="/h/P/repo")])
    D.s.git_roots = {"/h/P/repo"}
    D.step()
    D.s.tx["sid-a"] = ([say("You've hit your 5-hour limit", D.s.t + 1)], D.s.t + 1)
    D.s.t += 600
    D.s.trusted = {
        "/h/P",
        "/h/P/repo",
    }  # trusted meanwhile; the transcript still lives under /h/P
    D.step()
    assert D.s.launched[-1]["mode"] == "resume" and D.s.launched[-1]["cwd"] == "/h/P"


# 2. A session is started when its transcript exists, whatever the state file or the tail says.
@test
def transcript_without_text_resumes(tmp):
    D = setup(tmp, [job(started=False)])
    D.s.tx["sid-a"] = ([], D.s.t)
    D.step()
    p = D.s.launched[0]
    assert p["mode"] == "resume" and "--session-id" not in p["args"], p


@test
def started_flag_without_transcript_starts_fresh(tmp):
    D = setup(tmp, [job(started=True)])
    D.step()
    p = D.s.launched[0]
    assert p["mode"] == "new" and p["prompt"].startswith("brief of a"), p
    assert D.q[0]["started"] is False


@test
def relaunch_after_stop_never_reuses_an_existing_session_id(tmp):
    D = setup(tmp, [job()])
    D.step()
    D.s.t += 1000
    D.s.use = (95, 10)
    D.step()  # no transcript after 15 min: stopped
    assert D.q[0]["status"] == "todo" and "NO TRANSCRIPT" in logged(D)
    D.s.tx["sid-a"] = ([], D.s.t)  # it was written just as it was stopped
    D.s.use, D.usage_at = (10, 10), -1e9
    D.step()
    assert D.s.launched[-1]["mode"] == "resume", D.s.launched[-1]


# 3. A dispatcher restart adopts what is still running instead of stopping and resuming it.
@test
def restart_adopts_live_sessions(tmp):
    D = setup(tmp, [job("a", status="running", t=iso(1.8e9)), job("b", t=iso(1.8e9 - 7200))])
    D.s.pids = {"sid-a": 1, "sid-b": 2}
    D.s.tx = {"sid-a": ([], D.s.t), "sid-b": ([], D.s.t)}
    D.adopt()
    D.step()
    assert [j["status"] for j in D.q] == ["running", "running"] and not D.s.launched
    assert not [c for c in D.s.calls if c[0] == "stop"], D.s.calls
    assert "ADOPTED b" in logged(D)
    D.s.t += 300
    D.s.tx["sid-b"] = ([say("RUN COMPLETE", D.s.t)], D.s.t)
    D.step()  # b began hours before the restart: not a quick job
    assert D.q[1]["status"] == "done" and "check_depth" not in D.q[1], D.q[1]


# 4. Each brief carries the session's real model for the commit trailer.
@test
def brief_names_the_real_model(tmp):
    trailer = "end with Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
    D = setup(
        tmp,
        [job(model="sonnet"), job("b", model="opus")],
        briefs={"a": trailer, "b": "x"},
    )
    D.step()
    D.step()
    a, b = (p["prompt"] for p in D.s.launched)
    assert "Claude Sonnet 5.6 <noreply" in a and "<MODEL>" not in a, a
    assert "Claude Opus 5.6" in b, b
    assert model_name("claude-opus-5-5") == "Opus 5.5"
    assert model_name("claude-opus-5") == "Opus 5"


# 5. Done in under 10 minutes: probably shallow, so it is flagged.
@test
def quick_done_is_flagged_check_depth(tmp):
    D = setup(tmp, [job(), job("b")])
    D.step()
    D.step()
    D.s.t += 300
    D.s.tx["sid-a"] = ([say("RUN COMPLETE", D.s.t)], D.s.t)
    D.step()
    assert D.q[0]["status"] == "done" and D.q[0].get("check_depth") is True
    assert "DONE a CHECK DEPTH" in logged(D)
    D.s.t += 3600
    D.s.tx["sid-b"] = ([say("RUN COMPLETE", D.s.t)], D.s.t)
    D.step()
    assert D.q[1]["status"] == "done" and "check_depth" not in D.q[1], D.q[1]


# 6. Scratch worktrees and workspaces go under ~/.cache/auto/ws, never /tmp.
@test
def scratch_space_is_under_cache_ws(tmp):
    D = setup(tmp, [job(), job("b", dir="/tmp/x")])
    D.step()
    assert (
        "/h/.cache/auto/ws/" in D.s.launched[0]["prompt"]
        and "never /tmp" in D.s.launched[0]["prompt"]
    )
    D.step()
    assert (
        len(D.s.launched) == 1
        and D.q[1]["status"] == "failed"
        and "under /tmp" in logged(D)
    )


# 7. The week-usage ceiling is a setting per run.
@test
def week_ceiling_is_a_setting(tmp):
    D = setup(tmp, [job()], week_ceiling=80)
    D.s.use = (10, 70)
    D.step()
    assert D.s.launched
    D = setup(tmp, [job()], week_ceiling=65)
    D.s.use = (10, 70)
    D.step()
    assert not D.s.launched and "WAIT usage 10 week 70" in logged(D)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            cli(["run"])
    except SystemExit:
        pass
    else:
        raise AssertionError("run without --week-ceiling was accepted")
    assert cli(["run", "--week-ceiling", "65"]).week_ceiling == 65


# 8. Sleep, idle and the lid switch are inhibited while jobs remain, and released at the end.
@test
def sleep_is_inhibited_while_jobs_remain(tmp):
    D = setup(tmp, [job(), job("b")])
    D.s.finish = True
    D.run()
    c = [x[0] for x in D.s.calls if x[0] != "stop"]
    assert c[0] == "inhibit" and c[-1] == "release" and c.count("release") == 1, c
    assert [j["status"] for j in D.q] == ["done", "done"]
    D = setup(tmp, [job()])
    D.s.mem = None  # anything that crashes the loop
    try:
        D.run()
    except TypeError:
        pass
    assert D.s.calls[-1][0] == "release", D.s.calls


# 9. Parallel sessions are gated on free memory, not on a count of two (Léon lifted the limit 2026-12-09).
@test
def default_max_is_six_and_memory_is_the_gate(tmp):
    assert cli(["run", "--week-ceiling", "65"]).max == 6
    D = setup(tmp, [job(n) for n in "abcdefg"])
    assert D.max_n == 6
    for _ in range(7):
        D.step()
    assert [j["status"] for j in D.q] == ["running"] * 6 + ["todo"]


@test
def start_needs_floor_plus_peak_free(tmp):
    D = setup(tmp, [job()])
    D.s.mem = (7900, 8000)
    D.step()
    assert not D.s.launched and "WAIT memory 7900 < 8000" in logged(D)
    D = setup(tmp, [job()])
    D.s.mem = (8100, 8000)
    D.step()
    assert D.s.launched
    D = setup(tmp, [job()], floor=4000, peak=1000)  # both are settings
    D.s.mem = (5100, 8000)
    D.step()
    assert D.s.launched
    a = cli(["run", "--week-ceiling", "65", "--floor", "4000", "--peak", "1000"])
    assert (a.floor, a.peak) == (4000, 1000)
    a = cli(["run", "--week-ceiling", "65"])
    assert (a.floor, a.peak) == (6000, 2000)


@test
def slice_is_sized_from_available_memory(tmp):
    assert slice_limits(20000) == ["MemoryHigh=13856M", "MemoryMax=15904M", "MemorySwapMax=3G"]
    assert slice_limits(9000)[1] == "MemoryMax=6144M"  # the minimum, whatever is free
    assert slice_limits(9000)[0] == "MemoryHigh=4096M"
    D = setup(tmp, [job()])
    D.s.mem, D.s.finish = (20000, 8000), True
    D.run()
    assert ("slice", slice_limits(20000)) in D.s.calls, D.s.calls


# 10. A question a finished session leaves for Léon reaches the vault's My Todos.
TODOS = "# My Todos\n\n## P\n\n- [x] old one\n      [[Guides/old]]\n\n## other\n\n- [ ] keep me\n"


def finish(tmp, report=None, last="", todos=TODOS, project=None, folder=None):
    """Run one job to DONE with this report and last message; (Dispatcher, My Todos after)."""
    D = setup(tmp, [job()], briefs={"a": "Report: `~/r.md`, results first."})
    D.s.home = tmp
    os.makedirs(os.path.join(tmp, "project-brain/Inbox"))
    path = os.path.join(tmp, "project-brain/Inbox/My Todos.md")
    with open(path, "w", newline="") as f:
        f.write(todos)
    if report is not None:
        with open(os.path.join(tmp, "r.md"), "w") as f:
            f.write(report)
    if project:
        os.makedirs(os.path.join(folder, "docs"))
        with open(os.path.join(folder, "docs/project-state.yaml"), "w") as f:
            f.write(f"project: {project}\ngoal: x\n")
    D.step()
    if folder:  # only now: the dispatcher refuses to launch under /tmp, where tmp is
        D.q[0].update(dir=folder, cwd=folder)
    D.s.tx["sid-a"] = ([say(last + "\nRUN COMPLETE", D.s.t + 1)], D.s.t + 1)
    D.s.t += 3600
    D.step()
    assert D.q[0]["status"] == "done", D.q[0]
    with open(path, newline="") as f:
        return D, f.read()


def notified(D):
    return [c for c in D.s.calls if c[0] == "notify"]


TWO = """# Result

## Questions for Léon

1. May the branch be merged?
   Advice: yes.
- Is the volume still needed?

## Notes

- not a question
"""
RESUME = " (`cd /h/P && claude --resume sid-a`)\n"


@test
def two_questions_go_under_the_project_heading(tmp):
    D, out = finish(tmp, TWO)
    added = (
        "- [ ] May the branch be merged? Advice: yes." + RESUME
        + "- [ ] Is the volume still needed?" + RESUME
    )
    assert out == TODOS.replace("[[Guides/old]]\n", "[[Guides/old]]\n" + added), out
    assert len(notified(D)) == 1 and "2" in notified(D)[0][2], D.s.calls


@test
def no_questions_changes_nothing(tmp):
    D, out = finish(tmp, "## Questions for Léon\n\nNone.\n\n## Notes\n- x\n")
    assert out == TODOS and not notified(D), out


@test
def rerun_adds_nothing_twice(tmp):
    D, out = finish(tmp, TWO)
    ticked = out.replace("- [ ] May", "- [x] May")
    path = os.path.join(tmp, "project-brain/Inbox/My Todos.md")
    with open(path, "w") as f:
        f.write(ticked)
    D.ask(D.q[0], "")
    assert open(path).read() == ticked and len(notified(D)) == 1


@test
def missing_heading_is_appended_and_line_endings_kept(tmp):
    before = "# My Todos\r\n\r\n## other\r\n- [ ] keep me"  # no final newline
    D, out = finish(tmp, TWO, todos=before)
    assert out.startswith(before + "\n\n## P\n\n- [ ] May"), repr(out)
    assert out.endswith("needed?" + RESUME), repr(out)


@test
def last_message_counts_and_the_heading_is_the_project_name(tmp):
    last = "All done.\n\n**Questions for Léon:**\n- Merge it?\n\nBranch is auto/x."
    D, out = finish(
        tmp,
        last=last,
        todos="## nix-config (mr-blue)\n## z\n",
        project="nix-config (mr-blue)",
        folder=os.path.join(tmp, "my nixos"),
    )
    d = shlex.quote(os.path.join(tmp, "my nixos"))
    assert out == (
        "## nix-config (mr-blue)\n"
        f"- [ ] Merge it? (`cd {d} && claude --resume sid-a`)\n## z\n"
    ), out


@test
def unwritable_todos_is_logged_and_the_job_stays_done(tmp):
    D, _ = finish(tmp, TWO)
    path = os.path.join(tmp, "project-brain/Inbox/My Todos.md")
    os.remove(path)
    os.mkdir(path)
    D.ask(D.q[0], "")
    assert "QUESTIONS NOT WRITTEN a" in logged(D) and "May the branch" in logged(D)
    assert len(notified(D)) == 2


# 11. Board items of an automatic away run: fresh clones of main, locked down, the branch fetched back.
#     Real git on throwaway repos; only processes, windows and transcripts are faked.
def sh(repo, *a):
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    return subprocess.run(["git", "-C", repo, *who, *a], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text):
    with open(os.path.join(repo, name), "w") as f:
        f.write(text)
    sh(repo, "add", name)
    sh(repo, "commit", "-qm", f"add {name}")


def live_repo(path):
    """A checkout the way they are left here: an origin, HEAD on a local-only commit above main, dirty files."""
    os.makedirs(path)
    sh(path, "init", "-q", "-b", "main")
    commit(path, "a", "one")
    sh(path, "remote", "add", "origin", "https://example.invalid/x.git")
    sh(path, "switch", "-q", "--detach")
    commit(path, "private", "never push")
    with open(os.path.join(path, "a"), "w") as f:
        f.write("unsaved work")
    return path


def snapshot(repo):
    """Everything about a live checkout that a job may not change; the auto/* branches are listed apart."""
    files = {}
    for d, subdirs, names in os.walk(repo):
        subdirs[:] = [s for s in subdirs if s not in (".git", ".jj")]
        files.update({os.path.join(d, n): open(os.path.join(d, n)).read() for n in names})
    refs = [r for r in sh(repo, "for-each-ref").splitlines() if "/auto/" not in r and "refs/jj/" not in r]
    rest = [sh(repo, *a) for a in (["rev-parse", "HEAD"], ["status", "--porcelain"], ["remote", "-v"], ["config", "--local", "-l"])]
    return files, refs, rest, os.path.exists(os.path.join(repo, ".git/FETCH_HEAD"))


def item(d, id="x-1", **kw):
    """What `cmode unattended --json` prints for one item (tests.sh runs the real output through)."""
    args = ["--model", "sonnet", "--settings", '{"effortLevel":"medium"}', "--strict-mcp-config"]
    args += ["--mcp-config", '{"mcpServers":{}}', "--permission-mode", "auto"]
    return {"id": id, "project": "My App", "dir": d, "paths": [], "args": args, "prompt": "Build this. Task: x", **kw}


def away(tmp, **kw):
    """(Dispatcher over an away run with one queued item, its live repo, its clone, its branch)."""
    home = os.path.join(tmp, "home")
    live = live_repo(os.path.join(home, "Projects/App"))
    run = os.path.join(tmp, "run")
    s = Fake(home)
    add_jobs(run, [item(live, **kw)], s.t)
    s.trusted = {os.path.join(home, "Projects"), os.path.join(home, ".cache/auto/ws")}
    D = Dispatcher(run, s)
    name = D.q[0]["name"]
    return D, live, os.path.join(D.ws, name, "App"), "auto/" + name


def end(D, text="RUN COMPLETE"):
    """The first job's session says this, and the dispatcher looks an hour later."""
    sid = D.q[0]["sid"]
    D.s.tx[sid] = ([say(text, D.s.t + 1)], D.s.t + 1)
    D.s.t += 3600
    D.step()


@test
def away_job_starts_in_a_fresh_clone_of_main(tmp):
    D, live, clone, branch = away(tmp)
    before = snapshot(live)
    D.step()
    p = D.s.launched[0]
    assert p["cwd"] == os.path.dirname(clone) and D.q[0]["status"] == "running", p
    assert sh(clone, "rev-parse", "HEAD") == sh(live, "rev-parse", "main")  # not the local-only commit
    assert not os.path.exists(os.path.join(clone, "private")) and open(os.path.join(clone, "a")).read() == "one"
    assert sh(clone, "remote") == "" and sh(clone, "branch", "--show-current") == branch
    assert re.fullmatch(r"auto/\d{4}-\d\d-\d\d-x-1", branch), branch
    assert snapshot(live) == before


@test
def away_brief_names_the_clone_the_rules_and_the_finish_line(tmp):
    D, live, clone, branch = away(tmp)
    D.step()
    p = D.s.launched[0]["prompt"]
    for want in (clone, live, branch, "Build this. Task: x", "RUN COMPLETE", "Questions for Léon", "board item `x-1` of My App", "Claude Sonnet 5.6 <noreply"):
        assert want in p, want
    assert "trust dialog" not in p and "{" not in p, p


@test
def away_job_is_locked_down(tmp):
    D, *_ = away(tmp)
    D.step()
    p = D.s.launched[0]
    a = p["args"]
    assert a.count("--settings") == 1 and p["away"] is True
    s = json.loads(a[a.index("--settings") + 1])
    assert s == {"effortLevel": "medium", "permissions": {"blockWritesOutsideWorkingDirectories": True, "denyInsteadOfPrompting": True}}, s
    deny = next(x for x in a if x.startswith("--disallowedTools=")).split("=", 1)[1].split(",")
    for c in ("git push:*", "git -C * push *", "jj git push:*", "gh:*", "sudo:*", "ssh:*", "wrangler:*", "systemctl:*", "hyprctl:*", "kitten:*", "npm publish:*", "crew-land:*", "crew-away:*"):
        assert {f"Bash({c})", f"Bash(rtk {c})"} <= set(deny), c  # the rtk hook rewrites before rules match
    assert {"AskUserQuestion", "mcp__*"} <= set(deny), deny
    assert not a[-1].startswith("--"), a  # the prompt follows: an open variadic flag would swallow it
    assert json.load(open(os.path.join(D.d, "mcp-none.json"))) == {"mcpServers": {}}  # usage() reads it


@test
def hand_made_job_gets_exactly_the_old_arguments(tmp):
    D = setup(tmp, [job()])
    D.step()
    p = D.s.launched[0]
    assert p["args"] == ["--model", "sonnet", "--effort", "high", "--strict-mcp-config", f"--mcp-config={tmp}/mcp-none.json", f"--disallowedTools={DENY}", "--session-id", "sid-a", "-n", "a", "--remote-control", "a"], p["args"]
    assert not p.get("away")
    assert "Bash(gh:*)" not in DENY and "Bash(gh pr:*)" in DENY


@test
def away_job_also_clones_the_repos_its_paths_name(tmp):
    D, live, clone, branch = away(tmp, paths=["a", "vault/Ideas/not-there-yet.md", "~/Projects/group/inner/a", "~/notes.md", "nowhere/x.md"])
    vault, inner = (live_repo(os.path.join(D.s.home, "Projects", r)) for r in ("vault", "group/inner"))
    live_repo(os.path.join(D.s.home, "Projects/unnamed"))
    D.step()
    folder = os.path.dirname(clone)
    assert sorted(os.listdir(folder)) == ["App", "group", "vault"], os.listdir(folder)
    for r in ("vault", "group/inner"):
        assert sh(os.path.join(folder, r), "remote") == "" and sh(os.path.join(folder, r), "branch", "--show-current") == branch
    assert vault in D.s.launched[0]["prompt"] and inner in D.s.launched[0]["prompt"]


@test
def away_job_never_falls_back_to_projects(tmp):
    D, live, clone, _ = away(tmp)
    D.s.trusted = {os.path.join(D.s.home, "Projects")}
    D.step()
    assert not D.s.launched and D.q[0]["status"] == "failed" and "UNTRUSTED" in logged(D), logged(D)
    assert D.ws in logged(D) and not os.path.exists(D.ws)


@test
def failed_clone_leaves_no_folder_and_starts_nothing(tmp):
    D, live, clone, _ = away(tmp)
    sh(live, "branch", "-m", "main", "trunk")
    D.step()
    assert not D.s.launched and D.q[0]["status"] == "failed" and "no main branch" in logged(D), logged(D)
    assert not os.listdir(D.ws)


@test
def folder_of_someone_else_is_not_used(tmp):
    D, live, clone, _ = away(tmp)
    os.makedirs(clone)
    D.step()
    assert not D.s.launched and "is not this job's" in logged(D), logged(D)


@test
def finished_branch_reaches_the_real_repo_and_nothing_else_changes(tmp):
    D, live, clone, branch = away(tmp)
    before = snapshot(live)
    D.step()
    commit(clone, "b", "two")
    sh(clone, "tag", "stray")
    sh(clone, "branch", "other")
    end(D)
    assert D.q[0]["status"] == "done" and sh(live, "rev-parse", branch) == sh(clone, "rev-parse", "HEAD")
    assert snapshot(live) == before, (snapshot(live), before)
    assert "FETCHED" in logged(D) and ("stop", D.q[0]["sid"]) in D.s.calls


@test
def finished_branch_never_overwrites_one_that_is_there(tmp):
    D, live, clone, branch = away(tmp)
    sh(live, "branch", branch)  # on the local-only commit
    there = sh(live, "rev-parse", branch)
    D.step()
    commit(clone, "b", "two")
    end(D)
    assert sh(live, "rev-parse", branch) == there and D.q[0]["status"] == "done"
    assert "NOT FETCHED" in logged(D) and clone in logged(D) and len(notified(D)) == 1


@test
def job_without_commits_adds_no_branch_and_loose_files_are_named(tmp):
    D, live, clone, branch = away(tmp)
    D.step()
    with open(os.path.join(clone, "loose"), "w") as f:
        f.write("x")
    end(D)
    assert "NO COMMITS" in logged(D) and "UNCOMMITTED" in logged(D), logged(D)
    assert sh(live, "for-each-ref", "refs/heads/auto") == ""


@test
def finished_branch_shows_in_a_jj_repo_at_once(tmp):
    if not shutil.which("jj"):
        return
    D, live, clone, branch = away(tmp)
    subprocess.run(["jj", "git", "init", "--colocate", live], check=True, capture_output=True)
    D.step()
    commit(clone, "b", "two")
    before = snapshot(live)
    end(D)
    cmd = ["jj", "-R", live, "--ignore-working-copy", "bookmark", "list", "--quiet", "-T", 'name ++ "\\n"']
    assert branch in subprocess.run(cmd, capture_output=True, text=True).stdout.split()
    assert snapshot(live) == before


@test
def paused_away_job_resumes_in_its_own_clone(tmp):
    D, live, clone, branch = away(tmp)
    D.step()
    commit(clone, "b", "half done")
    end(D, "You've hit your 5-hour limit")
    a, b = D.s.launched
    assert b["mode"] == "resume" and b["cwd"] == a["cwd"] and b["away"] is True
    lock_a, lock_b = ([x for x in p["args"] if x.startswith(("--disallowed", "{"))] for p in (a, b))
    assert lock_a == lock_b and len(lock_a) == 3 and os.path.exists(os.path.join(clone, "b"))
    D.s.pids.clear()
    os.rename(os.path.dirname(clone), D.ws + "/gone")
    D.q[0]["status"] = "todo"
    D.step()  # its clone is gone: never start it again in an empty one
    assert len(D.s.launched) == 2 and D.q[0]["status"] == "failed" and "is gone" in logged(D)


@test
def add_keeps_the_queue_and_takes_an_item_once(tmp):
    home, run = os.path.join(tmp, "home"), os.path.join(tmp, "run")
    d = os.path.join(home, "Projects/App")
    assert add_jobs(run, [item(d)], 1.8e9) == 1
    with open(os.path.join(run, "state.json")) as f:
        q = json.load(f)
    q[0]["status"] = "done"  # finished and waiting for Léon: not again, not even on another day
    with open(os.path.join(run, "state.json"), "w") as f:
        json.dump(q, f)
    assert add_jobs(run, [item(d), item(d, "x-2")], 1.8e9 + 86400 * 3) == 1
    with open(os.path.join(run, "state.json")) as f:
        q = json.load(f)
    assert [(j["id"], j["status"]) for j in q] == [("x-1", "done"), ("x-2", "todo")], q
    assert len({j["sid"] for j in q}) == 2


def self_test():
    import tempfile

    base = tempfile.mkdtemp(prefix="crew-away-test-")
    bad = []
    for t in TESTS:
        try:
            t(os.path.join(base, t.__name__))
        except Exception as e:  # report every failing rule, not only the first
            bad.append(f"FAIL {t.__name__}: {type(e).__name__} {e}")
    shutil.rmtree(base, ignore_errors=True)
    print("\n".join(bad) or f"self-test ok ({len(TESTS)} tests)")
    return 1 if bad else 0


def cli(argv):
    ap = argparse.ArgumentParser(prog="crew-away", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", default=os.path.expanduser("~/.cache/auto"), help="the run folder (default ~/.cache/auto)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", parents=[common], help="dispatch state.json until every job is done or failed")
    r.add_argument("--week-ceiling", type=int, required=True, help="start nothing new at or above this week usage %%; set it per run")
    r.add_argument("--session-ceiling", type=int, default=88, help="... or at or above this 5-hour usage %% (default 88)")
    r.add_argument("--max", type=int, default=6, help="hard upper bound on sessions at once (default 6); free memory is the real gate")
    r.add_argument("--floor", type=int, default=6000, help="MB MemAvailable that must stay free after a new session's peak (default 6000)")
    r.add_argument("--peak", type=int, default=2000, help="MB one more session is expected to take, tests included (default 2000)")
    q = sub.add_parser("add", help="queue the items `cmode unattended --json` prints, read from stdin")
    q.add_argument("--dir", default=os.path.expanduser("~/.local/state/crew-away"), help="the run folder (default ~/.local/state/crew-away)")
    t = sub.add_parser("tail", parents=[common], help="the last N messages of a job's transcript")
    t.add_argument("who", help="job name or session id")
    t.add_argument("n", nargs="?", type=int, default=20)
    return ap.parse_args(argv)


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv[:1] == ["_open"] and len(argv) == 2:
        return open_window(argv[1])
    a = cli(argv)
    if a.cmd == "tail":
        print(tail(a.dir, a.who, a.n, os.path.expanduser("~")))
        return 0
    if a.cmd == "add":
        try:
            items = json.load(sys.stdin)
        except ValueError:
            sys.exit("crew-away add: stdin is not the output of `cmode unattended --json`")
        print(f"queued {add_jobs(a.dir, items, time.time())} of {len(items)} item(s) in {a.dir}")
        return 0
    Dispatcher(a.dir, System(), a.max, a.floor, a.peak, a.week_ceiling, a.session_ceiling).run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
