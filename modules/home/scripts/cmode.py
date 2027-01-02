#!/usr/bin/env python3
"""cmode — the dashboard panes for Claude Code modes.

One binary, one subcommand per pane, so every pane shares a single palette and reads as one
system. Each pane is a Textual app sized to a Kitty split created by `claude-mode`.

Panes: tasks (what Claude is doing), brain (project/doc map), todo (my list + guide viewer),
status (spend, repo, tips), artifacts (files this session wrote), council (agent roster),
roblox (Studio/MCP/Rojo + the source tree),
sites (up/down, latency and TLS days left per Blitsol domain).

Not a pane: `cmode unattended --json` prints the board items an automatic away run may take (read by
`crew-away add`), `cmode lint-backlog` names the items that would launch badly, and `cmode sessions` lists every open session with whether it is safe to close,
and `cmode sessions restore` reopens the ones a crash took.

Design brief: clear, uncluttered, well-structured. One accent per pane, one thin rule under the
header, generous left padding, no nested boxes.

Note on mounting: Textual's remove_children() and mount() are both awaitable and deferred, so
every rebuild awaits them in order. Mounting straight after a non-awaited remove raises
DuplicateIds, which is why dynamic widgets carry classes rather than ids.
"""

import argparse
import calendar
import concurrent.futures
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import textwrap
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import yaml
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Label, ListItem, ListView, Markdown, Static, Tree

HOME = Path.home()
CLAUDE_DIR = HOME / ".claude"
TASKS_DIR = CLAUDE_DIR / "tasks"
VAULT = Path(os.environ.get("CMODE_VAULT", HOME / "project-brain"))
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
COST_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "claude-cost"
OBSIDIAN_CONF = (
    Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "obsidian/obsidian.json"
)


# The kitty window running the session these panes belong to, handed over by claude-mode.
CLAUDE_WIN = os.environ.get("CMODE_CLAUDE_WIN", "")
# The note picked in BRAIN, read by TODO's guide: one file per Claude window, so two windows
# do not overwrite each other's pick.
SELECTION = STATE_DIR / f"cmode-selection-{CLAUDE_WIN}"


def send_to_claude(text: str) -> bool:
    """Type `text` into the Claude Code prompt, without submitting it.

    This is the panes' half of the conversation: Claude reads what they write to disk, and they
    write into its prompt. Deliberately no trailing newline — a pane should never send a prompt
    on Léon's behalf, only compose one for him to edit and send.
    """
    if not CLAUDE_WIN:
        return False
    try:
        subprocess.run(
            ["kitten", "@", "send-text", "--match", f"id:{CLAUDE_WIN}", "--", text],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def vault_registered() -> bool:
    """Whether Obsidian knows VAULT, which is what makes an obsidian:// URI resolve."""
    try:
        conf = json.loads(OBSIDIAN_CONF.read_text())
        target = str(VAULT.resolve())
        return any(
            str(Path(v.get("path", "")).resolve()) == target
            for v in (conf.get("vaults") or {}).values()
            if isinstance(v, dict)
        )
    except (OSError, json.JSONDecodeError, AttributeError, RuntimeError):
        return False


# --- palette -----------------------------------------------------------------
# JARVIS: near-black with a blue cast, one cyan primary, lavender for "mine", muted everything
# else. Deliberately few colours — colour carries meaning here, not decoration.
BG = "#070b10"
PANEL = "#0d1319"
EDGE = "#1b2733"
TEXT = "#c6d4e1"
DIM = "#5b6b7c"
CYAN = "#38bdf8"
LAV = "#a78bfa"
OK = "#50fa7b"
WARN = "#f1fa8c"
ERR = "#ff5555"

CSS = f"""
Screen {{ background: {BG}; color: {TEXT}; }}
#head {{ height: 1; padding: 0 1; color: {CYAN}; text-style: bold; background: {BG}; }}
#rule {{ height: 1; padding: 0 1; color: {EDGE}; }}
#body {{ padding: 0 1; background: {BG}; }}
VerticalScroll {{ scrollbar-size: 1 1; scrollbar-background: {BG}; scrollbar-color: {EDGE}; }}
/* 1fr, not auto: the list must fill the pane and scroll inside it, however many tasks there are. */
ListView {{ background: {BG}; border: none; height: 1fr; }}
ListView > ListItem {{ background: {BG}; }}
ListView > ListItem.--highlight {{ background: {PANEL}; }}
ListView:focus > ListItem.--highlight {{ background: {PANEL}; }}
/* a blank line before every project block, none above the first */
ListView > ListItem.grp {{ padding-top: 1; }}
ListView > ListItem.grp.first {{ padding-top: 0; }}
Tree {{ background: {BG}; height: 1fr; }}
#body {{ height: 1fr; }}
Tree > .tree--cursor {{ background: {PANEL}; color: {CYAN}; }}
Tree > .tree--guides {{ color: {EDGE}; }}
Tree > .tree--guides-selected {{ color: {CYAN}; }}
Markdown {{ background: {BG}; }}
.empty {{ padding: 1 1; color: {DIM}; }}
#card {{
  width: 90%; max-width: 100; height: auto; max-height: 80%;
  background: {PANEL}; border: round {CYAN}; padding: 1 2;
}}
"""


def rule(width: int = 160) -> str:
    return f"[{EDGE}]{'─' * width}[/]"


def tool(name: str) -> str:
    """Absolute path of one of Léon's commands, or "" if it is not installed.

    Panes are started by `kitten @ launch`, i.e. from the Kitty *server's* environment, so PATH
    can be thinner here than in his shell. claude-mode passes its own PATH through, but fall back
    to the profile directories so a pane still works if that ever stops being true.
    """
    found = shutil.which(name)
    if found:
        return found
    for d in (
        HOME / ".nix-profile/bin",
        Path("/etc/profiles/per-user") / os.environ.get("USER", "nobody") / "bin",
        Path("/run/current-system/sw/bin"),
    ):
        p = d / name
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return ""


def run(cmd, cwd=None, timeout: float = 2.0) -> str:
    """Shell out defensively: a pane must never die because a command is missing."""
    try:
        out = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def esc(text: str) -> str:
    """Make free text safe inside Rich markup: a literal `[` must not open a tag."""
    return str(text).replace("[", r"\[")


def wrap_hang(text: str, width: int, hang: int = 2) -> list:
    """Wrap `text` to `width` columns; continuation lines carry a hanging indent of `hang`.

    Plain text in, plain lines out (the caller escapes and colours). The first line is assumed to
    sit after a glyph of `hang` columns, so every line has `width - hang` columns of text.
    """
    room = max(10, width - hang)
    return textwrap.wrap(str(text), room, break_on_hyphens=False) or [""]


def ago(seconds) -> str:
    """'12s', '5m', '3h', '2d': how long ago, for the 'updated ... ago' on panels."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


class PaneApp(App):
    """Shared chrome: a header, a rule, a body, and a poll loop driven by a cheap signature."""

    CSS = CSS
    TITLE_TEXT = "PANE"
    POLL = 2.0
    BINDINGS = [
        Binding("q", "quit", "quit", show=False),
        Binding("r", "force", "refresh", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Static(self.TITLE_TEXT, id="head")
        yield Static(rule(), id="rule")
        yield Vertical(id="body")

    async def on_mount(self) -> None:
        self._sig = None
        self._head = (self.TITLE_TEXT, "")
        await self.refresh_pane(force=True)
        self.set_interval(self.POLL, self.refresh_pane)
        self.set_interval(
            5.0, self.tick_head
        )  # keeps 'updated Ns ago' moving between rebuilds

    async def action_force(self) -> None:
        await self.refresh_pane(force=True)

    def data_time(self):
        """Epoch seconds of the data on screen, or None for a pane that is always live."""
        return None

    def tick_head(self) -> None:
        self.set_head(*self._head)

    def cols(self) -> int:
        """Columns available to wrapped text: the pane minus body padding and the scrollbar."""
        try:
            return max(24, self.size.width - 3)
        except Exception:
            return 80

    def set_head(self, title: str, meta: str = "") -> None:
        stamp = self.data_time()
        if stamp:
            age = f"updated {ago(time.time() - stamp)} ago"
            meta = f"{meta} · {age}" if meta else age
        text = f"{title}  [{DIM}]{meta}[/]" if meta else title
        self.query_one("#head", Static).update(text)

    def signature(self):
        """Cheap value that changes only when the data changes, so we rebuild rarely."""
        return time.time() // self.POLL

    async def refresh_pane(self, force: bool = False) -> None:
        sig = self.signature()
        if not force and sig == self._sig:
            return
        self._sig = sig
        body = self.query_one("#body", Vertical)
        try:
            widgets, head = self.build()
        except Exception:
            widgets = [
                Static(
                    f"[{ERR}]pane error[/]\n{traceback.format_exc()}", classes="empty"
                )
            ]
            head = (self.TITLE_TEXT, "error")
        await body.remove_children()
        if widgets:
            await body.mount_all(widgets)
        self._head = head
        self.set_head(*head)
        await self.after_build()

    async def after_build(self) -> None:
        """Hook for panes that need to touch a widget once it is mounted."""

    def build(self):
        """Return (widgets, (title, meta)). Pure: no mounting, so errors are easy to report."""
        raise NotImplementedError


class DetailScreen(ModalScreen):
    """Full text of one item — the panes are small, so detail gets its own surface."""

    CSS = CSS
    BINDINGS = [Binding("escape,q,enter", "dismiss", "close", show=False)]

    def __init__(self, title: str, body: str) -> None:
        super().__init__()
        self._title = title
        self._body = body

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="card"):
            yield Static(f"[{CYAN}][b]{self._title}[/b][/]")
            yield Static(rule(96))
            yield Static(self._body or f"[{DIM}]no description[/]")


# --- tasks -------------------------------------------------------------------

GLYPH = {
    "completed": (f"[{OK}]✓[/]", DIM),
    "in_progress": (f"[{CYAN}]●[/]", TEXT),
    "pending": (f"[{DIM}]○[/]", DIM),
    "blocked": (f"[{WARN}]▲[/]", WARN),
}


def session_task_dir():
    """Claude Code keeps tasks in ~/.claude/tasks/<session-id>/; never guess another session's."""
    sid = os.environ.get("CMODE_SESSION_ID", "")
    d = TASKS_DIR / Path(sid).name if sid else None
    return d if d is not None and d.is_dir() else None


def no_tasks_msg():
    if not os.environ.get("CMODE_SESSION_ID"):
        return "no session id, run /rapid or claude-mode again"
    return "no tasks in this session"


def load_tasks():
    d = session_task_dir()
    if d is None:
        return []
    tasks = []
    for f in d.glob("*.json"):
        try:
            data = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("subject"):
            tasks.append(data)
    order = {"in_progress": 0, "blocked": 1, "pending": 2, "completed": 3}

    def key(t):
        try:
            num = int(t.get("id", 0) or 0)
        except (TypeError, ValueError):
            num = 0
        return (order.get(t.get("status", "pending"), 9), num)

    tasks.sort(key=key)
    return tasks


def bar(done: int, total: int, width: int = 20) -> str:
    if total <= 0:
        return f"[{EDGE}]{'━' * width}[/]"
    fill = round(width * done / total)
    return f"[{CYAN}]{'━' * fill}[/][{EDGE}]{'━' * (width - fill)}[/]"


def in_dash() -> bool:
    """Whether this pane runs in the cmode-dash OS window (not docked beside the chat)."""
    win = os.environ.get("KITTY_WINDOW_ID", "")
    try:
        ls = json.loads(run(["kitten", "@", "ls", "--match", f"id:{win}"]) or "[]")
        return bool(win) and ls[0].get("wm_class") == "cmode-dash"
    except (ValueError, IndexError, AttributeError):
        return False


def tab_match() -> list:
    # window_id, not id: for tabs `id:` is the tab id, which is not the window id.
    return ["--match", f"window_id:{os.environ.get('KITTY_WINDOW_ID', '')}"]


def attention_flag():
    """The permission-prompt flag, or None. Owner of the file: hooks.nix notify-attention.sh.

    Cleared when the session's task dir changed after the flag was written (Claude moved on), and
    by `r`. Returns (path, mtime_ns, message).
    """
    sid = Path(os.environ.get("CMODE_SESSION_ID", "")).name
    if not sid:
        return None
    flag = STATE_DIR / f"cmode-attention-{sid}"
    try:
        mtime = flag.stat().st_mtime_ns
        message = flag.read_text().strip()
    except OSError:
        return None
    d = session_task_dir()
    if d is not None:
        try:
            newest = max(p.stat().st_mtime_ns for p in [d, *d.glob("*.json")])
        except (OSError, ValueError):
            newest = 0
        if newest > mtime:
            flag.unlink(missing_ok=True)
            return None
    return flag, mtime, message


def attention_banner(flag, width: int = 80) -> str:
    """The top of the tasks pane saying what is waiting, wrapped to `width` ("" when nothing is)."""
    if not flag:
        return ""
    lines = wrap_hang(flag[2] or "waiting for you", width)
    return f"[b {WARN}]▲ " + "\n  ".join(esc(ln) for ln in lines) + "[/]"


def clear_attention_flag():
    f = attention_flag()
    if f:
        f[0].unlink(missing_ok=True)


def attention(tasks):
    """Announce blocked tasks and permission prompts not announced before; returns them.

    Each item notifies once per session: the keys live in STATE_DIR so a restarted pane does not
    repeat itself (a prompt is keyed by its flag file's mtime, so a new prompt notifies again).
    In the dash the tasks tab also comes to the front.
    """
    sid = Path(os.environ.get("CMODE_SESSION_ID", "")).name
    if not sid:
        return []
    seen_f = STATE_DIR / f"cmode-notified-{sid}"
    try:
        seen = set(seen_f.read_text().split())
    except OSError:
        seen = set()
    items = [t for t in tasks if t.get("status") == "blocked"]
    key = lambda t: str(t.get("id") or t["subject"])  # noqa: E731
    flag = attention_flag()
    if flag:
        items.append(
            {"id": f"prompt-{flag[1]}", "subject": flag[2] or "waiting for you"}
        )
    new = [t for t in items if key(t) not in seen]
    if not new:
        return []
    try:
        seen_f.write_text("\n".join(seen | {key(t) for t in new}))
    except OSError:
        pass  # still notify; worst case a restart repeats it
    if in_dash():
        run(["kitten", "@", "focus-tab"] + tab_match())
    for t in new:
        run(
            [
                "notify-send",
                "-a",
                "Claude Code",
                "-u",
                "normal",
                "Needs you",
                t["subject"][:200],
            ]
        )
    return new


class TasksApp(PaneApp):
    """What Claude is doing, and how far along it is."""

    TITLE_TEXT = "CLAUDE · TASKS"
    POLL = 1.5
    BINDINGS = PaneApp.BINDINGS + [Binding("enter", "detail", "detail", show=False)]

    def signature(self):
        flag = attention_flag()
        d = session_task_dir()
        if d is None:
            return ("none", no_tasks_msg(), flag and flag[1], self.cols())
        return (
            str(d),
            tuple(sorted((f.name, f.stat().st_mtime) for f in d.glob("*.json"))),
            flag and flag[1],
            self.cols(),
        )

    def data_time(self):
        d = session_task_dir()
        try:
            return max(f.stat().st_mtime for f in d.glob("*.json")) if d else None
        except (OSError, ValueError):
            return None

    async def action_force(self) -> None:
        clear_attention_flag()
        await super().action_force()

    def build(self):
        self._tasks = load_tasks()
        attention(self._tasks)
        alert = any(t.get("status") == "blocked" for t in self._tasks) or bool(
            attention_flag()
        )
        if alert != getattr(self, "_alert", False) and in_dash():
            run(
                ["kitten", "@", "set-tab-title"]
                + tab_match()
                + ["▲ tasks" if alert else "tasks"]
            )
        self._alert = alert
        self._keep = self._list_index()
        total = len(self._tasks)
        done = sum(1 for t in self._tasks if t.get("status") == "completed")
        banner = attention_banner(attention_flag(), self.cols())
        lead = [Static(banner), Static("")] if banner else []
        if not total:
            return lead + [Static(no_tasks_msg(), classes="empty")], (
                "CLAUDE · TASKS",
                "waiting" if banner else "idle",
            )

        active = next(
            (t for t in self._tasks if t.get("status") == "in_progress"), None
        )
        now = (
            (active.get("activeForm") or active.get("subject")) if active else "waiting"
        )
        items = []
        for t in self._tasks:
            glyph, colour = GLYPH.get(t.get("status", "pending"), GLYPH["pending"])
            lines = wrap_hang(t.get("subject") or "", self.cols())
            body = "\n  ".join(esc(ln) for ln in lines)
            items.append(ListItem(Label(f"{glyph} [{colour}]{body}[/]")))
        now_lines = "\n  ".join(esc(ln) for ln in wrap_hang(now, self.cols()))
        widgets = lead + [
            Static(f"{bar(done, total)}  [{DIM}]{done}/{total}[/]"),
            Static(""),
            Static(f"[{CYAN}]▸[/] {now_lines}"),
            Static(""),
            ListView(*items),
        ]
        return widgets, ("CLAUDE · TASKS", f"{done}/{total}")

    def _list_index(self):
        try:
            return self.query_one(ListView).index
        except Exception:
            return None

    async def after_build(self) -> None:
        keep = getattr(self, "_keep", None)
        if keep is None:
            return
        try:
            lv = self.query_one(ListView)
        except Exception:
            return
        if 0 <= keep < len(self._tasks):
            lv.index = keep

    def action_detail(self) -> None:
        idx = self._list_index()
        if idx is None or not (0 <= idx < len(self._tasks)):
            return
        t = self._tasks[idx]
        meta = f"status: {t.get('status', '?')}"
        blocked = t.get("blockedBy") or []
        if blocked:
            meta += f"   blocked by: {', '.join(str(b) for b in blocked)}"
        self.push_screen(
            DetailScreen(
                t.get("subject", "task"),
                f"[{DIM}]{meta}[/]\n\n{t.get('description', '')}",
            )
        )


# --- brain -------------------------------------------------------------------

WIKILINK = re.compile(r"\[\[([^\]|#]+)")


def vault_notes():
    """Every note in the brain vault mapped to the notes it links to."""
    if not VAULT.is_dir():
        return {}
    notes = {}
    for f in sorted(VAULT.rglob("*.md")):
        if ".obsidian" in f.parts or ".trash" in f.parts:
            continue
        try:
            notes[f] = WIKILINK.findall(f.read_text(errors="replace"))
        except OSError:
            continue
    return notes


class BrainApp(PaneApp):
    """The project brain: projects, their docs, and how they link.

    A radial mindmap is unreadable in a terminal pane, so the legible form here is a tree with
    link counts. The radial view is Obsidian's own graph over the same vault: `g` opens it (on a
    Projects/ note: that project's graph, the note plus everything one link away), `o` opens the
    highlighted note itself.
    """

    TITLE_TEXT = "PROJECT · BRAIN"
    POLL = 5.0
    BINDINGS = PaneApp.BINDINGS + [
        Binding("o", "open_note", "open in obsidian", show=False),
        Binding("g", "open_graph", "graph", show=False),
        Binding("h", "open_hud", "brain HUD window", show=False),
        Binding("s", "send_note", "send path to claude", show=False),
    ]

    def action_open_hud(self) -> None:
        """Open the Brain HUD (claude-mode hud: brain-graph data + a Firefox window)."""
        exe = shutil.which("claude-mode")
        if not exe:
            self.set_head(self.TITLE_TEXT, "claude-mode not on PATH")
            return
        try:
            subprocess.Popen(
                [exe, "hud"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.set_head(self.TITLE_TEXT, "opening HUD")
        except OSError:
            self.set_head(self.TITLE_TEXT, "could not start claude-mode")

    def action_send_note(self) -> None:
        """Put the highlighted note's path into Claude's prompt, for Léon to build a line around."""
        f = self._selected()
        if f is None:
            return
        if send_to_claude(f"{f} "):
            self.set_head(self.TITLE_TEXT, f"→ sent {f.stem[:24]}")
        else:
            self.set_head(self.TITLE_TEXT, "no session to send to")

    def signature(self):
        if not VAULT.is_dir():
            return ("none",)
        return tuple(
            sorted(
                (str(f.relative_to(VAULT)), f.stat().st_mtime)
                for f in VAULT.rglob("*.md")
                if ".obsidian" not in f.parts
            )
        )

    def build(self):
        notes = vault_notes()
        if not notes:
            msg = f"no vault at [{DIM}]{VAULT}[/]\nrun [b]brain-sync[/b] to build it"
            return [Static(msg, classes="empty")], ("PROJECT · BRAIN", "empty")

        tree = Tree(f"[{LAV}]brain[/]")
        tree.show_root = True
        tree.root.expand()

        # Group by top-level folder, so the shape of the vault is the shape of the tree.
        groups = {}
        for f in notes:
            rel = f.relative_to(VAULT)
            groups.setdefault(rel.parts[0] if len(rel.parts) > 1 else ".", []).append(f)

        for key in sorted(groups):
            label = "loose notes" if key == "." else key
            node = tree.root.add(f"[{CYAN}]{label}[/]  [{DIM}]{len(groups[key])}[/]")
            if key != ".":
                node.expand()
            for f in sorted(groups[key]):
                links = len(notes[f])
                suffix = f"  [{DIM}]→{links}[/]" if links else ""
                node.add_leaf(f"{f.stem}{suffix}", data=f)

        return [tree], ("PROJECT · BRAIN", f"{len(notes)} notes")

    def _selected(self):
        try:
            node = self.query_one(Tree).cursor_node
        except Exception:
            return None
        data = getattr(node, "data", None) if node is not None else None
        return data if isinstance(data, Path) else None

    def on_tree_node_selected(self, event) -> None:
        """Enter on a note fills the GUIDE pane.

        This is an event handler, not a key binding: Tree consumes Enter itself to select a node,
        so an app-level `enter` binding never fires — which is why Enter appeared to do nothing.
        """
        data = getattr(event.node, "data", None)
        if isinstance(data, Path):
            SELECTION.write_text(str(data))
            self.set_head("PROJECT · BRAIN", f"→ {data.stem[:28]}")

    def action_open_note(self) -> None:
        """Open the highlighted note in Obsidian itself."""
        f = self._selected()
        if f is None:
            return
        try:
            rel = f.relative_to(VAULT)
        except ValueError:
            return
        self._obsidian(
            f"open?vault={quote(VAULT.name)}&file={quote(str(rel.with_suffix('')))}"
        )

    def action_open_graph(self) -> None:
        """Open Obsidian's graph: the highlighted Projects/ note's own, else the whole vault's.

        obsidian-graph drives Obsidian's CLI; the obsidian:// URI cannot open a graph view, and
        with Obsidian already running it just looked dead.
        """
        exe = shutil.which("obsidian-graph")
        if not exe:
            self.set_head(self.TITLE_TEXT, "obsidian-graph not on PATH")
            return
        f = self._selected()
        project = None
        if f is not None and f.parent == VAULT / "Projects" and f.suffix == ".md":
            project = f.stem
        try:
            subprocess.Popen(
                [exe] + ([project] if project else []),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.set_head(self.TITLE_TEXT, f"graph: {project or 'vault'}")
        except OSError:
            self.set_head(self.TITLE_TEXT, "could not start obsidian-graph")

    def _obsidian(self, path: str) -> None:
        # Obsidian answers obsidian:// URIs only for vaults listed in its own obsidian.json, and
        # fails with an unhelpful "can't find the vault" dialog otherwise. Say so in the pane
        # instead, because from here the key just looked dead.
        if not vault_registered():
            self.set_head("PROJECT · BRAIN", "vault not registered — run brain-sync")
            return
        try:
            subprocess.Popen(
                ["xdg-open", f"obsidian://{path}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


# --- todo + guide ------------------------------------------------------------

TODO_FILE = VAULT / "Inbox" / "My Todos.md"
# Which projects are folded and whether done items show: one file per Claude window, like SELECTION.
TODO_VIEW = STATE_DIR / f"cmode-todo-{CLAUDE_WIN}.json"
CHECK = re.compile(r"^(\s*[-*]\s+\[)([ xX~])(\]\s*)(.*)$")
HEADING = re.compile(r"^##+\s+(.*\S)")
GUIDE_LINK = re.compile(r"\[\[Guides/([^\]|#]+)")
ANY_LINK = re.compile(r"\s*\[\[[^\]]*\]\]")
TODO_ORDER = {" ": 0, "~": 1, "x": 2}  # open first, then paused, then done


def strip_frontmatter(text: str) -> str:
    """Drop a leading YAML block so the GUIDE shows the note, not its metadata.

    Markdown has no frontmatter, so Textual renders the `---` fences as horizontal rules with a
    wall of keys between them — the first screen of every generated note was unreadable.
    """
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    return text[end + 4 :].lstrip("\n") if end != -1 else text


def parse_todos(text: str) -> list:
    """My Todos.md as [{"project", "items": [{"line", "state", "text", "guides"}]}].

    Owner of the format: brain_sync.py writes the file, Claude appends `## <project>` blocks of
    `- [ ]` / `- [x]` / `- [~]` (paused) items, each followed by an indented `[[Guides/<slug>]]`
    line. Other indented lines continue the item's text. Items above any heading go to "inbox".
    """
    groups, cur, last = [], None, None
    for i, line in enumerate(text.splitlines()):
        head = HEADING.match(line)
        if head:
            cur, last = {"project": head.group(1).strip(), "items": []}, None
            groups.append(cur)
            continue
        m = CHECK.match(line)
        if m:
            if cur is None:
                cur = {"project": "inbox", "items": []}
                groups.append(cur)
            body = m.group(4)
            last = {
                "line": i,
                "state": m.group(2).lower(),
                "text": ANY_LINK.sub("", body).strip(),
                "guides": GUIDE_LINK.findall(body),
            }
            cur["items"].append(last)
        elif last is not None and line[:1].isspace() and line.strip():
            last["guides"] += GUIDE_LINK.findall(line)
            more = ANY_LINK.sub("", line).strip()
            if more:
                last["text"] = f"{last['text']} {more}".strip()
        else:
            last = None
    return groups


def read_todo_groups() -> list:
    """CMODE_PROJECTS (comma list) keeps only matching `## project` blocks: the per-group dashboards.

    Line numbers stay those of the whole file, so toggling a box still writes the right line.
    """
    try:
        groups = parse_todos(TODO_FILE.read_text(errors="replace"))
    except OSError:
        return []
    want = [
        w.strip().lower()
        for w in os.environ.get("CMODE_PROJECTS", "").split(",")
        if w.strip()
    ]
    if not want:
        return groups
    return [g for g in groups if any(w in g["project"].lower() for w in want)]


def todo_view():
    """(folded projects, show done, backlog by kind) for this window."""
    try:
        d = json.loads(TODO_VIEW.read_text())
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return set(d.get("collapsed") or []), bool(d.get("done")), bool(d.get("by_kind"))


def save_todo_view(collapsed, show_done: bool, by_kind: bool = False) -> None:
    view = {"collapsed": sorted(collapsed), "done": show_done, "by_kind": by_kind}
    try:
        TODO_VIEW.write_text(json.dumps(view))
    except OSError:
        pass  # the view just resets on the next start


def todo_counts(items) -> tuple:
    """(open, paused, done) for one project's items."""
    return tuple(sum(1 for i in items if i["state"] == s) for s in (" ", "~", "x"))


def todo_guide_path(row):
    """The guide a todo row links to (first `[[Guides/<slug>]]` whose note exists), else None."""
    if not row or row[0] != "item":
        return None
    root = (VAULT / "Guides").resolve()
    for slug in row[2]["guides"]:
        f = (root / f"{slug}.md").resolve()
        if f.is_file() and root in f.parents:  # a slug like ../x must not leave Guides/
            return f
    return None


def todo_rows(groups, collapsed, show_done: bool) -> list:
    """The rows on screen, in order: ("head", project, group) then ("item", line, item)."""
    rows = []
    for g in groups:
        if not g["items"]:
            continue
        rows.append(("head", g["project"], g))
        if g["project"] in collapsed:
            continue
        for it in sorted(g["items"], key=lambda i: TODO_ORDER[i["state"]]):
            if it["state"] != "x" or show_done:
                rows.append(("item", it["line"], it))
    return rows


def todo_head_text(g, collapsed, show_done: bool) -> str:
    """`v project  open 3`, with a dim `+2 done` while done items are folded away."""
    n_open, _, n_done = todo_counts(g["items"])
    arrow = "▸" if g["project"] in collapsed else "▾"
    colour = TEXT if n_open else DIM
    hidden = f"  [{DIM}]+{n_done} done[/]" if n_done and not show_done else ""
    return (
        f"[{DIM}]{arrow}[/] [{LAV}][b]{esc(g['project'])}[/b][/]"
        f"  [{colour}]open {n_open}[/]{hidden}"
    )


def todo_item_lines(it, width: int) -> list:
    """One item as markup lines: glyph, wrapped text with a hanging indent, `guide` / `no guide` tag."""
    glyph, colour = {
        " ": (f"[{CYAN}]○[/]", TEXT),
        "~": (f"[{DIM}]⏸[/]", DIM),
        "x": (f"[{OK}]✓[/]", DIM),
    }[it["state"]]
    plain = wrap_hang(
        it["text"], width - 2
    )  # 2 columns of indent under the project header
    # Backlog items come through here too, with a state but no guide of their own ("guides": None).
    tag = "guide" if it["guides"] else "no guide" if it["guides"] == [] and it["state"] == " " else ""
    extra = []
    if tag and len(plain[-1]) + 2 + len(tag) <= width - 4:
        extra = [f"  [{DIM}]{tag}[/]"]
    lines = [f"[{colour}]{esc(ln)}[/]" for ln in plain]
    if extra:
        lines[-1] += extra[0]
    elif tag:
        lines.append(f"[{DIM}]{tag}[/]")
    return [f"  {glyph} {lines[0]}"] + [f"    {ln}" for ln in lines[1:]]


def toggle_todo(lineno: int) -> None:
    try:
        lines = TODO_FILE.read_text(errors="replace").splitlines()
    except OSError:
        return
    if not (0 <= lineno < len(lines)):
        return
    m = CHECK.match(lines[lineno])
    if not m:
        return
    flip = " " if m.group(2).lower() == "x" else "x"
    lines[lineno] = f"{m.group(1)}{flip}{m.group(3)}{m.group(4)}"
    TODO_FILE.write_text("\n".join(lines) + "\n")


# --- claude backlog ------------------------------------------------------------
# `claude_todos` in a repo's docs/project-state.yaml (owner: the project-state convention, read
# by state-render.py too) are Claude's own backlog. Each may carry `kind`; the kind picks the
# model, effort, tools and opening prompt of the session `launch_session` starts for it.
# Panes stay read-only: the launched session is the one told to close the todo in the yaml.

PROJECTS_DIR = HOME / "Projects"
BACKLOG_ROOT = (
    PROJECTS_DIR  # PROJECTS_DIR is rebound to ~/.claude/projects further down
)
BACKLOG_DEPTH = 4  # how far under PROJECTS_DIR to look for repos
BACKLOG_SKIP = {
    "node_modules",
    "venv",
    "target",
    "dist",
    "build",
    "result",
    "vendor",
    "__pycache__",
}
# next/later/in_progress are what claude_todos really use ("open" is the my_todos word); blocked
# waits on something and done is closed, so neither is offered for launching.
BACKLOG_OPEN = ("open", "in_progress", "next", "later")
BACKLOG_TTL = 30.0  # seconds a repo scan is reused
# state files outside ~/Projects that carry claude_todos too (/etc/nixos holds the laptop's own);
# CMODE_BACKLOG_EXTRA="" turns them off (the tests do)
BACKLOG_EXTRA = [
    Path(x) for x in os.environ.get("CMODE_BACKLOG_EXTRA", "/etc/nixos").split(":") if x
]
NO_KIND = "no kind on this task - add `kind: research|plan|build|review` in docs/project-state.yaml"
CLOSING = (
    "When this is finished and verified, set status: done and closed: {today} on claude_todos "
    "id {id} in docs/project-state.yaml, in the same change. If it is not fully done, leave it "
    "open and say what is left.\n"
    "Before you end, add each question you leave for Léon to {todos} as one new `- [ ]` line under "
    "its `## {name}` heading (add the heading at the end if it is missing), ending with "
    "(`cd {folder} && claude --resume <id>`), where <id> is what `echo $CLAUDE_CODE_SESSION_ID` "
    "prints. Change no existing line and add no question twice."
)
# The closing of an item an automatic away run takes: it works in a clone and cannot reach the vault. How to
# end, and where questions go, is crew-away's part of the brief (AWAY_BRIEF there).
AWAY_CLOSING = (
    "When this is finished and verified, set status: done and closed: {today} on claude_todos "
    "id {id} in docs/project-state.yaml of your clone, in the same commit. If it is not fully done, "
    "or your clone has no such id, leave that file alone and say what is left."
)
AWAY_KINDS = ("research", "vet", "build", "chore")  # Léon, 2027-01-02: plan items never
# Interface: the `claude` CLI flags at 2.1.329, owner Anthropic (--model, --settings, --strict-mcp-config,
# --mcp-config, --tools, --allowedTools, --permission-mode, --name). Every flag value is one argv element
# and a variadic flag (--tools, --allowedTools, --mcp-config) is always followed by another flag, so none
# can swallow the prompt. `tools` is the permission allow-list (--allowedTools); `builtin` is the set of
# built-in tools loaded at all (--tools), which also keeps their schemas out of the start context.
# `mcp` ({name: server config}) opts MCP servers back in; no preset has one, so a session starts with no
# MCP servers or claude.ai connectors (about 14k tokens). Effort goes in as --settings effortLevel, not
# --effort: the flag adds about 4.5k start tokens, the setting sets the same level (CLAUDE_EFFORT).
# `lead` opens the prompt, so it never starts with a dash and review can start with `/review`.
LAUNCH_PRESETS = {
    "research": {
        "model": "sonnet",
        "effort": "medium",
        # Write/Edit so the finding lands in the note or file `done_when` names; the Bash list is
        # read-and-fetch only (clone shallow, vet, query), never install or run what was fetched
        "builtin": "Read,Grep,Glob,WebSearch,WebFetch,Bash,Write,Edit",
        "tools": "Read,Grep,Glob,WebSearch,WebFetch,Write,Edit,Bash(rg:*),Bash(fd:*),Bash(gh:*),"
        "Bash(git clone:*),Bash(git log:*),Bash(curl:*),Bash(jq:*),Bash(nix search:*),"
        "Bash(nix eval:*),Bash(just vet:*)",
        "lead": "Research this and write the finding with sources (URLs or file paths) where "
        "'Done when' says. Do not edit code. Task: ",
    },
    "plan": {
        "model": "opus",
        "effort": "high",
        "mode": "plan",
        "lead": "Plan this, do not implement it. Task: ",
    },
    "build": {
        "model": "sonnet",
        "effort": "medium",
        "mode": "auto",
        "lead": "Build this. The tests must be green before it counts as done. Task: ",
    },
    "review": {
        "model": "opus",
        "effort": "high",
        "builtin": "Read,Grep,Glob,Bash",
        "tools": "Read,Grep,Glob,Bash(jj diff:*),Bash(jj log:*),Bash(git diff:*),Bash(git log:*),"
        "Bash(git clone:*),Bash(gitleaks:*),Bash(just vet:*)",
        "lead": "/review ",
    },
    "vet": {
        "model": "sonnet",
        "effort": "medium",
        "builtin": "Read,Grep,Glob,WebSearch,WebFetch,Bash,Write,Edit",
        "tools": "Read,Grep,Glob,WebSearch,WebFetch,Write,Edit,Bash(gh:*),Bash(git clone:*),"
        "Bash(git log:*),Bash(rg:*),Bash(fd:*),Bash(just vet:*),Bash(curl:*),Bash(jq:*)",
        "lead": "Vet this: shallow-clone it into your scratchpad, run `just -f "
        "~/Projects/claude-env/justfile vet <clone>`, read its README, LICENSE and install steps, "
        "and never install, build or run it. Write the verdict (licence, safety, fit) where "
        "'Done when' says. Task: ",
    },
    "chore": {
        "model": "haiku",
        "effort": "low",
        "mode": "auto",
        "lead": "Make this one small change, check it worked, and do nothing else. Task: ",
    },
    "audit": {
        "model": "opus",
        "effort": "high",
        "builtin": "Read,Grep,Glob,WebSearch,WebFetch,Bash,Write,Edit,Skill",
        "tools": "Read,Grep,Glob,WebSearch,WebFetch,Write,Edit,Skill,Bash(rg:*),Bash(fd:*),"
        "Bash(gh:*),Bash(git log:*),Bash(git diff:*),Bash(gitleaks:*),Bash(curl:*),Bash(jq:*)",
        "lead": "Audit this with the named skill and write the findings, worst first, where "
        "'Done when' says. Do not change the thing you audit. Task: ",
    },
}
# `model: local:<name>` runs the session on an Ollama model through its Anthropic-compatible API
# (Ollama docs: integrations/claude-code); shortcut: assumes `ollama serve` is up, the preview
# says so. Upgrade when local models get a service unit.
LOCAL_ENV = (
    "ANTHROPIC_BASE_URL=http://localhost:11434",
    "ANTHROPIC_AUTH_TOKEN=ollama",
    "ANTHROPIC_API_KEY=",
)
# group order of the backlog's by-kind view; an item with no or an unknown kind goes last
BACKLOG_KINDS = ("plan", "research", "build", "chore", "review", "vet", "audit")
CONTEXT_FILES = 3  # linked notes inlined into the prompt
CONTEXT_CHARS = 4000  # per note, so a big file cannot crowd out the task


# the full ids are pins for the work Opus 5.6 reroutes to them anyway (user-config.nix says which)
MODELS = ("haiku", "sonnet", "opus", "fable", "claude-opus-5-5", "claude-opus-5")
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def declared_mcp_servers():
    """{name: config} of the MCP servers mcp.nix declares: always-on ones and those started on demand."""
    servers = {}
    for f in (HOME / ".claude/mcp-on-demand.json", HOME / ".claude.json"):
        try:
            servers |= json.loads(f.read_text()).get("mcpServers") or {}
        except (OSError, ValueError):
            pass
    return servers


def _names(val):
    """A yaml list or comma string as a list of non-empty names."""
    items = val if isinstance(val, list) else str(val or "").split(",")
    return [str(x).strip() for x in items if str(x).strip()]


def _is_local(model) -> bool:
    return isinstance(model, str) and model.startswith("local:") and len(model) > 6


def _resolve(path, project_dir) -> Path | None:
    """A todo path as a file: relative to the project, else to ~/Projects (crew-vault/Ideas/...)."""
    for base in (Path(project_dir), PROJECTS_DIR):
        p = (base / str(path)).expanduser()
        if p.is_file():
            return p
    return None


def context_pack(todo, project_dir) -> list:
    """Prompt lines that hand the session what it would otherwise go and find: the text of up to
    CONTEXT_FILES linked notes or docs, and, for work already started, where to look first."""
    lines = []
    for path in _names(todo.get("paths"))[:CONTEXT_FILES]:
        p = _resolve(path, project_dir)
        if p and p.suffix in (".md", ".yaml", ".yml", ".txt"):
            try:
                body = p.read_text(errors="replace")
            except OSError:
                continue
            cut = (
                "\n[... truncated, read the file for the rest]"
                if len(body) > CONTEXT_CHARS
                else ""
            )
            lines.append(
                f"--- {path} ---\n{body[:CONTEXT_CHARS].rstrip()}{cut}\n--- end {path} ---"
            )
    if todo.get("status") == "in_progress":
        lines.append(
            "This task was started before: read `jj log` (or `git log`) and any progress notes in "
            "the files above before you change anything, and continue rather than redo."
        )
    return lines


def backlog_problems(todo, servers=None) -> list:
    """Why this backlog item would launch badly, in words; empty when it is set up right."""
    probs = []
    kind = todo.get("kind")
    if kind not in LAUNCH_PRESETS:
        probs.append(
            f"kind {kind!r} is not one of {', '.join(LAUNCH_PRESETS)}"
            if kind
            else "no kind"
        )
    model = todo.get("model")
    if model and model not in MODELS and not _is_local(model):
        probs.append(f"model {model!r} is not {', '.join(MODELS)} or local:<name>")
    if todo.get("effort") and todo.get("effort") not in EFFORTS:
        probs.append(f"effort {todo.get('effort')!r} is not {', '.join(EFFORTS)}")
    for key in ("model", "effort"):
        if not todo.get(key):
            probs.append(f"no {key}: judge it per task, the kind default is a fallback")
    if not todo.get("done_when"):
        probs.append("no done_when, so the session cannot tell when it is finished")
    wanted = _names(todo.get("mcp"))
    if wanted:
        servers = declared_mcp_servers() if servers is None else servers
        if missing := [s for s in wanted if s not in servers]:
            probs.append("mcp not declared: " + ", ".join(missing))
    return probs


def away_problems(todo) -> list:
    """Why an item marked `unattended: true` may not run by itself, on top of backlog_problems; empty
    when it may, or when it carries no mark."""
    mark, kind, status = (todo.get(k) for k in ("unattended", "kind", "status"))
    if not mark:
        return []
    probs = []
    if mark is not True:
        probs.append(f"the mark is {mark!r}, not true")
    if kind and kind not in AWAY_KINDS:
        probs.append(f"kind {kind!r} is not research, vet, build or chore")
    if status not in ("open", "next"):
        probs.append(f"status {status!r} is not open or next")
    probs += [f"it uses {k}" for k in ("mcp", "connectors") if todo.get(k)]
    if _is_local(todo.get("model")):
        probs.append("a local model cannot run a board session")
    if not re.fullmatch(r"[A-Za-z0-9]+([._-][A-Za-z0-9]+)*", str(todo["id"])):
        probs.append("the id cannot name a folder and a branch")
    return [f"unattended: {p}" for p in probs]


def launch_preview(todo) -> str:
    """One line: what a launch would get (model · effort · extra tools · mcp · skills)."""
    preset = LAUNCH_PRESETS.get(todo.get("kind"))
    if preset is None:
        return ""
    model = (
        todo.get("model")
        if (todo.get("model") in MODELS or _is_local(todo.get("model")))
        else preset["model"]
    )
    effort = todo.get("effort") if todo.get("effort") in EFFORTS else preset["effort"]
    dflt = {k: "" if todo.get(k) else " (default)" for k in ("model", "effort")}
    parts = [f"{model}{dflt['model']} · {effort}{dflt['effort']}"]
    if _is_local(model):
        parts.append("needs `ollama serve`")
    for label, key in (("+", "tools"), ("mcp ", "mcp"), ("skills ", "skills")):
        if names := _names(todo.get(key)):
            parts.append(label + ",".join(names))
    if todo.get("connectors"):
        parts.append("claude.ai connectors")
    return " · ".join(parts)


def launch_argv(todo, project_dir, servers=None, closing=CLOSING):
    """The `claude` command line for one backlog item, or None when its kind is not a preset.

    The item may override the preset's `model` and `effort`, and add `tools` (allow-list entries such
    as Write or Bash(nix run:*)), `mcp` (names from declared_mcp_servers, or `servers`) and `skills`
    (named in the prompt). Pure, and an argv rather than a shell string, so quotes, `$()` and newlines
    in the task text stay inside the one prompt argument.
    """
    preset = LAUNCH_PRESETS.get(todo.get("kind"))
    if preset is None:
        return None
    name = todo.get("project") or Path(project_dir).name
    prompt = [preset["lead"] + todo["text"]]
    for label, key in (
        ("Done when", "done_when"),
        ("Relevant paths", "paths"),
        ("Note", "note"),
    ):
        val = todo.get(key)
        if isinstance(val, list):
            val = ", ".join(str(v) for v in val)
        if val:
            prompt.append(f"{label}: {str(val).strip()}")
    skills, extra, wanted = (
        _names(todo.get("skills")),
        _names(todo.get("tools")),
        _names(todo.get("mcp")),
    )
    if skills:
        prompt.append("Use these skills: " + ", ".join(skills))
    prompt += context_pack(todo, project_dir)
    servers = declared_mcp_servers() if servers is None and wanted else (servers or {})
    chosen = {s: servers[s] for s in wanted if s in servers}
    if missing := [s for s in wanted if s not in servers]:
        prompt.append(
            "These MCP servers were asked for but are not declared, so work without them: "
            + ", ".join(missing)
        )
    closing = closing.format(
        today=time.strftime("%Y-%m-%d"),
        id=todo["id"],
        todos=TODO_FILE,
        name=name,
        folder=shlex.quote(str(project_dir)),
    )
    prompt.append(closing)
    model = todo.get("model")
    model = (
        model[6:] if _is_local(model) else model if model in MODELS else preset["model"]
    )
    effort = todo.get("effort") if todo.get("effort") in EFFORTS else preset["effort"]
    builtin = "builtin" in preset and list(
        dict.fromkeys(
            preset["builtin"].split(",")
            + [t.split("(")[0] for t in extra]
            + (["Skill"] if skills else [])
        )
    )
    settings = {"effortLevel": effort}
    if builtin and "Skill" not in builtin:
        # its start hook orders a Skill call before anything else, which can only fail here
        settings["enabledPlugins"] = {"superpowers@superpowers-marketplace": False}
    if todo.get("connectors") is True:
        # claude-env.claudeAi.connectors = false puts "false" in settings.json; only --settings beats it
        settings["env"] = {"ENABLE_CLAUDEAI_MCP_SERVERS": "true"}
    settings = json.dumps(settings, separators=(",", ":"))
    mcp = json.dumps(
        {"mcpServers": {**preset.get("mcp", {}), **chosen}}, separators=(",", ":")
    )
    argv = ["claude", "--model", model, "--settings", settings]
    # strict drops every server not named here, claude.ai connectors included; `connectors: true` keeps them
    strict = [] if todo.get("connectors") is True else ["--strict-mcp-config"]
    argv += strict + ["--mcp-config", mcp]
    if builtin:
        argv += ["--tools", ",".join(builtin)]
    if "tools" in preset or extra:
        allowed = ([preset["tools"]] if "tools" in preset else []) + extra
        argv += ["--allowedTools", ",".join(allowed)]
    if "mode" in preset:
        argv += ["--permission-mode", preset["mode"]]
    return argv + ["--name", f"{name}: {todo['id']}", "\n".join(prompt)]


def launch_session(todo, project_dir) -> bool:
    """Open the item as Claude Code in its own kitty OS window (so Hyprland tiles it), in its project."""
    argv = launch_argv(todo, project_dir)
    if argv is None:
        return False
    title = argv[argv.index("--name") + 1]
    # the kitty server's PATH is not ours: without --env the tab cannot find `claude`
    env = [f"PATH={os.environ.get('PATH', '')}"] + (
        list(LOCAL_ENV) if _is_local(todo.get("model")) else []
    )
    cmd = ["kitten", "@", "launch", "--type=os-window", "--cwd", str(project_dir)]
    cmd += ["--tab-title", title] + [x for e in env for x in ("--env", e)] + ["--"]
    try:
        done = subprocess.run(
            cmd + argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def open_window(argv, cwd) -> bool:
    """Run argv in a new kitty OS window through the remote control (same route as launch_session)."""
    env = f"PATH={os.environ.get('PATH', '')}"  # the kitty server's PATH is not ours
    cmd = [
        "kitten",
        "@",
        "launch",
        "--type=os-window",
        "--cwd",
        str(cwd),
        "--env",
        env,
        "--",
    ]
    try:
        done = subprocess.run(
            cmd + argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def backlog_dirs(root: Path = BACKLOG_ROOT) -> list:
    """Repos under root with a docs/project-state.yaml, one per project.

    Same walk as brain_sync.find_repos (separate Nix package, so not importable). A jj secondary
    workspace has a `.jj/repo` FILE and a git worktree a `.git` FILE: both are copies of a repo
    listed elsewhere, so they are skipped rather than shown once per copy.
    """
    found = []
    for dirpath, dirnames, _ in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames if not d.startswith(".") and d not in BACKLOG_SKIP
        ]
        if len(here.parts) - len(root.parts) >= BACKLOG_DEPTH:
            dirnames[:] = []
        if (here / "docs/project-state.yaml").is_file() and not (
            (here / ".jj/repo").is_file() or (here / ".git").is_file()
        ):
            found.append(here)
    extra = (
        [x for x in BACKLOG_EXTRA if (x / "docs/project-state.yaml").is_file()]
        if root == BACKLOG_ROOT
        else []
    )
    return sorted(found) + extra


class _StateLoader(yaml.SafeLoader):
    """SafeLoader that says where a bad scalar (month 13) sits; plain PyYAML raises with no line."""

    def construct_object(self, node, deep=False):
        try:
            return super().construct_object(node, deep)
        except ValueError as e:
            raise yaml.constructor.ConstructorError(
                None, None, str(e), node.start_mark
            ) from e


def read_backlog(dirs, broken=None, marked=False) -> list:
    """[{"project", "dir", "items"}] of open claude_todos; with `marked` also the blocked, paused or
    planned ones that carry `unattended`, for lint to name.

    A repo whose yaml does not parse shows nothing; pass a list as `broken` to collect
    "path:line: why" for each such file.
    """
    groups = []
    for d in dirs:
        path = d / "docs/project-state.yaml"
        try:
            state = yaml.load(path.read_text(encoding="utf-8"), Loader=_StateLoader)
            todos = state["claude_todos"]
            name = state.get("project")
        except (yaml.YAMLError, UnicodeDecodeError) as e:
            if broken is not None:
                if isinstance(e, UnicodeDecodeError):
                    line, why = e.object[: e.start].count(b"\n") + 1, "not UTF-8"
                else:
                    mark = getattr(e, "problem_mark", None)
                    line = mark.line + 1 if mark else 1
                    why = getattr(e, "problem", None) or str(e).splitlines()[0]
                broken.append(f"{path}:{line}: {why}")
            continue
        except (OSError, TypeError, KeyError, AttributeError):
            continue  # unreadable, not a mapping, or no backlog
        items = []
        for t in todos if isinstance(todos, list) else []:
            if not (
                isinstance(t, dict) and t.get("id") and isinstance(t.get("text"), str)
            ):
                continue
            if t.get("status") in BACKLOG_OPEN or (
                marked and t.get("unattended") and t.get("status") not in ("done", "cut")
            ):
                items.append({**t, "id": str(t["id"]), "project": str(name or d.name)})
        if items:
            groups.append({"project": str(name or d.name), "dir": d, "items": items})
    return groups


def backlog_rows(groups, by_kind: bool = False) -> list:
    """("head", project, group) then ("item", "<dir>:<id>", item), like todo_rows.

    by_kind regroups the items under one head per kind, in BACKLOG_KINDS.
    """
    if by_kind:
        kinds = {k: [] for k in (*BACKLOG_KINDS, "no kind")}
        for g in groups:
            for it in g["items"]:
                k = it.get("kind") if it.get("kind") in BACKLOG_KINDS else "no kind"
                kinds[k].append({**it, "dir": g["dir"]})
        groups = [
            {"project": k, "dir": None, "items": v} for k, v in kinds.items() if v
        ]
    rows = []
    for g in groups:
        rows.append(("head", g["project"], g))
        rows += [
            ("item", f"{it.get('dir', g['dir'])}:{it['id']}", {"dir": g["dir"], **it})
            for it in g["items"]
        ]
    return rows


def backlog_item_lines(it, width: int, with_project: bool = False) -> list:
    """A backlog item as todo_item_lines draws it, with its kind as a leading badge."""
    badge = it.get("kind") if it.get("kind") in LAUNCH_PRESETS else "?"
    where = f"{it['project']}: " if with_project else ""
    away = "[away] " if it.get("unattended") else ""
    lines = todo_item_lines(
        {"state": " ", "text": f"[{badge}] {away}{where}{it['text']}", "guides": None},
        width,
    )
    if preview := launch_preview(it):
        lines.append(f"    [{DIM}]{esc(preview[: width - 6])}[/]")
    probs = backlog_problems(it, {} if it.get("mcp") is None else None) + away_problems(it)
    if probs:
        lines.append(f"    [{WARN}]! {esc('; '.join(probs)[: width - 8])}[/]")
    return lines


def lint_backlog(root: Path = BACKLOG_ROOT) -> int:
    """`cmode lint-backlog`: every open backlog item that would launch badly, and every open item
    in My Todos.md without a guide that exists, one line each."""
    servers, bad, broken = declared_mcp_servers(), 0, []
    for g in read_backlog(backlog_dirs(root), broken, marked=True):
        for it in g["items"]:
            probs = backlog_problems(it, servers) if it.get("status") in BACKLOG_OPEN else []
            if probs := probs + away_problems(it):
                bad += 1
                print(
                    f"{g['dir']}/docs/project-state.yaml  {it['id']}: {'; '.join(probs)}"
                )
    for line in broken:
        print(line)
    if broken:
        print(f"{len(broken)} state file(s) do not parse")
    if bad:
        print(f"{bad} backlog item(s) with problems")
    if not (bad or broken):
        print("backlog: every open item is launchable")
    bare = [
        it
        for g in read_todo_groups()
        for it in g["items"]
        if it["state"] == " " and not todo_guide_path(("item", it["line"], it))
    ]
    for it in bare:
        print(f"{TODO_FILE}:{it['line'] + 1}  no guide: {it['text'][:70]}")
    return 1 if bad or broken or bare else 0


def unattended(root: Path = BACKLOG_ROOT) -> int:
    """`cmode unattended --json`: the marked items that pass every check, oldest `added` first.

    Interface: [{id, project, dir, paths, args, prompt}], read by `crew-away add` (crew-away.py).
    `args` are the claude flags only: crew-away names the session and adds the prompt itself.
    """
    ready, broken = [], []
    for g in read_backlog(backlog_dirs(root), broken):
        for it in g["items"]:
            if not it.get("unattended") or backlog_problems(it, {}) or away_problems(it):
                continue
            argv = launch_argv(it, g["dir"], {}, AWAY_CLOSING)
            job = {
                "id": it["id"],
                "project": it["project"],
                "dir": str(g["dir"]),
                "paths": _names(it.get("paths")),
                "args": argv[1 : argv.index("--name")],
                "prompt": argv[-1],
            }
            ready.append((str(it.get("added") or "9999"), job))
    for line in broken:
        print(line, file=sys.stderr)
    print(json.dumps([job for _, job in sorted(ready, key=lambda r: r[0])], indent=1))
    return 0


class TodoApp(PaneApp):
    """My list, grouped by project, and the step-by-step guide Claude wrote for me."""

    TITLE_TEXT = "MY TODO"
    POLL = 2.0
    _by_kind = False  # backlog view: grouped by project, or by kind (key k)
    BINDINGS = PaneApp.BINDINGS + [
        # space ticks an item, or folds the project block when the cursor is on its header
        Binding("space", "toggle", "toggle", show=False),
        Binding("d", "toggle_done", "show done", show=False),
        # priority, because `tab` is Textual's own focus-next key: a plain binding never fires
        # while the ListView holds focus. `g` is the same action for anyone who expects a letter.
        Binding("tab", "swap", "guide/list", show=False, priority=True),
        Binding("g", "swap", "guide/list", show=False),
        Binding("s", "send_todo", "send to claude", show=False),
        Binding("b", "backlog", "claude backlog", show=False),
        Binding("l", "launch", "launch", show=False),
        Binding("k", "kind", "backlog by project/kind", show=False),
    ]

    async def on_mount(self) -> None:
        self._view = "list"
        self._guide_path = None
        self._guide_todo = None
        self._rows = []
        self._dirs, self._dirs_at = [], 0.0
        self._collapsed, self._show_done, self._by_kind = todo_view()
        await super().on_mount()

    def _cursor_row(self):
        idx = self._list_index()
        return (
            self._rows[idx] if idx is not None and 0 <= idx < len(self._rows) else None
        )

    async def action_send_todo(self) -> None:
        """Hand the highlighted todo to Claude as the next thing to work on."""
        row = self._cursor_row()
        if self._view != "list" or row is None or row[0] != "item":
            return
        if send_to_claude(f"{row[2]['text']} "):
            self.set_head("MY TODO", "→ sent to claude")
        else:
            self.set_head("MY TODO", "no session to send to")

    def _projects(self) -> list:
        """Repos with a backlog, rescanned at most every BACKLOG_TTL seconds."""
        if time.time() - self._dirs_at > BACKLOG_TTL:
            self._dirs, self._dirs_at = backlog_dirs(), time.time()
        return self._dirs

    async def action_backlog(self) -> None:
        self._view = "list" if self._view == "backlog" else "backlog"
        self._dirs_at = 0.0  # entering the view starts from a fresh scan
        await self.refresh_pane(force=True)

    async def action_kind(self) -> None:
        if self._view != "backlog":
            return
        self._by_kind = not self._by_kind
        save_todo_view(self._collapsed, self._show_done, self._by_kind)
        await self.refresh_pane(force=True)

    async def action_launch(self) -> None:
        """Start a Claude session for the highlighted backlog item, or say why not."""
        row = self._cursor_row()
        if self._view != "backlog" or row is None or row[0] != "item":
            return
        item = row[2]
        if launch_argv(item, item["dir"]) is None:
            self.set_head("CLAUDE BACKLOG", NO_KIND)
        elif launch_session(item, item["dir"]):
            self.set_head("CLAUDE BACKLOG", "→ launched")
        else:
            self.set_head("CLAUDE BACKLOG", "launch failed")

    def signature(self):
        if self._view == "backlog":
            files = [d / "docs/project-state.yaml" for d in self._projects()]
            return (
                "backlog",
                self.cols(),
                *[(f, f.stat().st_mtime) for f in files if f.is_file()],
            )
        sel = SELECTION
        return (
            self._view,
            TODO_FILE.stat().st_mtime if TODO_FILE.is_file() else 0,
            sel.read_text(errors="replace") if sel.is_file() else "",
            self.cols(),
        )

    def data_time(self):
        if self._view != "list" or not TODO_FILE.is_file():
            return None
        return TODO_FILE.stat().st_mtime

    async def action_swap(self) -> None:
        # Opened from a todo, show its guide or say it has none; from elsewhere, BRAIN's pick.
        row = self._cursor_row() if self._view == "list" else None
        self._guide_path = todo_guide_path(row)
        self._guide_todo = row[2]["text"] if row and row[0] == "item" else None
        self._view = "guide" if self._view == "list" else "list"
        await self.refresh_pane(force=True)

    def build(self):
        if self._view == "backlog":
            return self._build_backlog()
        return self._build_guide() if self._view == "guide" else self._build_list()

    def _build_backlog(self):
        cur = self._cursor_row()
        self._keep = (cur[:2] if cur else None, self._list_index())
        groups = read_backlog(self._projects())
        self._rows = backlog_rows(groups, self._by_kind)
        if not groups:
            msg = f"no open claude_todos under [{DIM}]{PROJECTS_DIR}[/]\nb → my todo"
            return [Static(msg, classes="empty")], ("CLAUDE BACKLOG", "empty")
        items = []
        for i, (kind, _, obj) in enumerate(self._rows):
            if kind == "head":
                n = len(obj["items"])
                text = f"[{LAV}][b]{esc(obj['project'])}[/b][/]  [{TEXT}]open {n}[/]"
                items.append(
                    ListItem(Label(text), classes="grp first" if i == 0 else "grp")
                )
            else:
                items.append(
                    ListItem(Label("\n".join(backlog_item_lines(obj, self.cols(), self._by_kind))))
                )
        n_open = sum(len(g["items"]) for g in groups)
        return [ListView(*items)], (
            "CLAUDE BACKLOG",
            f"open {n_open} · by {'kind' if self._by_kind else 'project'}"
            " · k switches · enter launches · b back",
        )

    def _build_guide(self):
        sel = SELECTION
        path = self._guide_path
        if path is None and self._guide_todo:
            msg = f"{esc(self._guide_todo)}\n\n[{WARN}]no guide for this todo yet[/]"
            return [Static(msg, classes="empty")], ("GUIDE", "none · tab → my todo")
        if path is None and sel.is_file():
            candidate = Path(sel.read_text(errors="replace").strip())
            path = candidate if candidate.is_file() else None
        if path is None:
            msg = "pick a note in the BRAIN pane (Enter) to read it here"
            return [Static(msg, classes="empty")], ("GUIDE", "tab → my todo")
        self._guide_text = strip_frontmatter(path.read_text(errors="replace"))
        return [VerticalScroll(Markdown())], ("GUIDE", path.stem[:40])

    def _build_list(self):
        cur = self._cursor_row()
        self._keep = (cur[:2] if cur else None, self._list_index())
        groups = read_todo_groups()
        self._rows = todo_rows(groups, self._collapsed, self._show_done)
        if not groups:
            msg = f"no list yet at [{DIM}]{TODO_FILE.name}[/]\nrun [b]brain-sync[/b] to create it"
            return [Static(msg, classes="empty")], ("MY TODO", "empty")
        items, first = [], True
        for kind, _, obj in self._rows:
            if kind == "head":
                text = todo_head_text(obj, self._collapsed, self._show_done)
                items.append(
                    ListItem(Label(text), classes="grp first" if first else "grp")
                )
                first = False
            else:
                items.append(
                    ListItem(Label("\n".join(todo_item_lines(obj, self.cols()))))
                )
        every = [i for g in groups for i in g["items"]]
        n_open, _, _ = todo_counts(every)
        meta = f"open {n_open}/{len(every)}" + (
            " · done shown" if self._show_done else ""
        )
        return [ListView(*items)], ("MY TODO", meta)

    def _list_index(self):
        try:
            return self.query_one(ListView).index
        except Exception:
            return None

    async def after_build(self) -> None:
        if self._view == "guide":
            try:
                await self.query_one(Markdown).update(getattr(self, "_guide_text", ""))
            except Exception:
                pass
            return
        keep, old = getattr(self, "_keep", (None, None))
        try:
            lv = self.query_one(ListView)
        except Exception:
            return
        lv.focus()  # the list is rebuilt on every change, and a fresh one starts unfocused
        # Follow the row, not the index: folding or ticking shifts everything below the cursor.
        for i, row in enumerate(self._rows):
            if keep is not None and row[:2] == keep:
                lv.index = i
                return
        if old is not None and self._rows:
            lv.index = min(old, len(self._rows) - 1)

    async def _fold(self, project: str) -> None:
        self._collapsed ^= {project}
        save_todo_view(self._collapsed, self._show_done, self._by_kind)
        await self.refresh_pane(force=True)

    async def action_toggle(self) -> None:
        row = self._cursor_row()
        if self._view != "list" or row is None:
            return
        if row[0] == "head":
            await self._fold(row[1])
            return
        toggle_todo(row[1])
        await self.refresh_pane(force=True)

    async def on_list_view_selected(self, event) -> None:
        """Enter folds or unfolds the project block under the cursor; in the backlog it launches."""
        if self._view == "backlog":
            await self.action_launch()
            return
        row = self._cursor_row()
        if self._view == "list" and row is not None and row[0] == "head":
            await self._fold(row[1])

    async def action_toggle_done(self) -> None:
        if self._view != "list":
            return
        self._show_done = not self._show_done
        save_todo_view(self._collapsed, self._show_done, self._by_kind)
        await self.refresh_pane(force=True)


# --- status ------------------------------------------------------------------


PROJECTS_DIR = CLAUDE_DIR / "projects"
RATE_CACHE = COST_DIR / "usd-eur.json"
LIMITS_FILE = COST_DIR / "limits.json"
FALLBACK_EUR = 0.92


def real_limits():
    """Claude's true 5-hour and 7-day limits, as persisted by the status line.

    These numbers exist only in the status-line payload, so claude-statusline.py mirrors them to
    limits.json on every turn. Stale or missing means the status line has not run yet.
    """
    try:
        data = json.loads(LIMITS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data.get("rate_limits"), dict) else None


NO_SESSION_DATA = "no data for this session"


def limits_are_mine(lim) -> bool:
    """limits.json is one global file, written by whichever session's status line ran last."""
    sid = os.environ.get("CMODE_SESSION_ID", "")
    return bool(sid) and lim.get("session_id") == sid


def until(epoch) -> str:
    """'3h 20m' until a reset, or empty if the stamp is missing or already past.

    The 7-day window resets days out, so days are carried rather than shown as '137h'.
    """
    try:
        left = int(epoch) - time.time()
    except (TypeError, ValueError):
        return ""
    if left <= 0:
        return ""
    mins = int(left) // 60
    days, mins = divmod(mins, 1440)
    hours, mins = divmod(mins, 60)
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {mins:02d}m" if hours else f"{mins}m"


def usd_to_eur() -> float:
    """Today's USD→EUR rate, cached for a day. Offline or blocked: fall back to a fixed rate."""
    today = time.strftime("%Y-%m-%d")
    try:
        cached = json.loads(RATE_CACHE.read_text())
        if cached.get("date") == today and cached.get("rate"):
            return float(cached["rate"])
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    out = run(
        [
            "curl",
            "-fsSL",
            "--max-time",
            "3",
            "https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR",
        ],
        timeout=4.0,
    )
    try:
        rate = float(json.loads(out)["rates"]["EUR"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return FALLBACK_EUR
    try:
        RATE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        RATE_CACHE.write_text(json.dumps({"date": today, "rate": rate}))
    except OSError:
        pass
    return rate


def usage_windows(hours=(1, 5)):
    """Tokens used in the last N hours, read from the session transcripts.

    Claude Code does not expose its own rate-limit counters on disk, but every transcript line
    carries a timestamp and a usage block, so the rolling windows can be measured directly.
    Only the tail of each recently-touched file is read — these grow to megabytes.
    """
    now = time.time()
    longest = max(hours) * 3600
    totals = {h: 0 for h in hours}
    if not PROJECTS_DIR.is_dir():
        return totals
    for f in PROJECTS_DIR.rglob("*.jsonl"):
        try:
            st = f.stat()
        except OSError:
            continue
        if now - st.st_mtime > longest:
            continue
        try:
            with open(f, "rb") as fh:
                if st.st_size > 4_000_000:
                    fh.seek(st.st_size - 4_000_000)
                    fh.readline()  # drop the partial line
                blob = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in blob.splitlines():
            if '"usage"' not in line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            usage = (rec.get("message") or {}).get("usage")
            stamp = rec.get("timestamp")
            if not isinstance(usage, dict) or not stamp:
                continue
            try:
                # Transcript stamps are UTC; timegm reads the struct as UTC, where mktime would
                # read it as local time and shift every reading by the offset.
                when = calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
            except (TypeError, ValueError):
                continue
            n = sum(
                usage.get(k) or 0
                for k in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "output_tokens",
                )
            )
            for h in hours:
                if now - when <= h * 3600:
                    totals[h] += n
    return totals


def spend_today():
    """Today's ledger totals: (cost_usd, tokens, sessions).

    The ledger is written by claude-statusline.py as session<TAB>cost<TAB>tokens<TAB>project.
    `cost` is what Claude Code reports per session, which on a subscription is the equivalent
    API value of the work — not money taken from a card. The pane labels it as such.
    """
    f = COST_DIR / f"{time.strftime('%Y-%m-%d')}.tsv"
    cost, tokens, sessions = 0.0, 0, 0
    try:
        lines = f.read_text(errors="replace").splitlines()
    except OSError:
        return cost, tokens, sessions
    for line in lines:
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        try:
            cost += float(parts[1])
            tokens += int(parts[2])
        except ValueError:
            continue
        sessions += 1
    return cost, tokens, sessions


def repo_state(cwd: Path):
    rows = []
    if run(["jj", "root"], cwd=cwd):
        desc = run(
            ["jj", "log", "-r", "@", "--no-graph", "-T", "description.first_line()"],
            cwd=cwd,
        )
        rows.append(("change", desc or "(no description)"))
        diff = run(["jj", "diff", "--stat"], cwd=cwd).splitlines()
        rows.append(("files", diff[-1].strip() if diff else "clean"))
    else:
        branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)
        if branch:
            rows.append(("branch", branch))
            dirty = run(["git", "status", "--porcelain"], cwd=cwd).splitlines()
            rows.append(("files", f"{len(dirty)} changed" if dirty else "clean"))
    return rows


def severity(frac: float):
    """Alert colour for a used fraction: peach from 80%, red from 95%, else None."""
    return ERR if frac >= 0.95 else (WARN if frac >= 0.80 else None)


def meter(used: float, budget: float, width: int = 14) -> str:
    """A proportion bar that turns amber then red as the budget is approached."""
    if budget <= 0:
        return f"[{EDGE}]{'━' * width}[/]"
    frac = max(0.0, min(1.0, used / budget))
    fill = round(width * frac)
    colour = severity(frac) or CYAN
    return (
        f"[{colour}]{'━' * fill}[/][{EDGE}]{'━' * (width - fill)}[/]"
        f" [{colour}]{frac * 100:3.0f}%[/]"
    )


def toks(n) -> str:
    """Token counts the way the status line writes them: 1.2M, 340k, 512."""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    if n >= 1e6:
        return f"{n / 1e6:.2f}M"
    if n >= 1e3:
        return f"{n / 1e3:.0f}k"
    return f"{n:.0f}"


# --- status: limit forecast, context warning, session stall labels ------------
# Pure functions: every time is an argument, so the tests feed fixtures and never read the clock.

LIMIT_WINDOWS = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}
WORKING_S, STALLED_S, RECENT_S = 20, 180, 2 * 3600


def clock(epoch, now) -> str:
    """'14:20' for a time today, 'Thu 14:20' for another day."""
    t = time.localtime(epoch)
    same_day = time.strftime("%Y%m%d", t) == time.strftime(
        "%Y%m%d", time.localtime(now)
    )
    return time.strftime("%H:%M" if same_day else "%a %H:%M", t)


def forecast(pct, resets_at, now, window):
    """Burn-rate projection for one rate-limit window: (state, hit).

    The window started at resets_at - window, so the rate is pct / time elapsed since then and
    `hit` is the epoch at which that rate reaches 100%. State is "over" (already at the limit),
    "stale" (resets_at has passed, pct belongs to the previous window), "unknown" (no usable
    numbers, or no time elapsed to measure a rate from), "before" (hit lands before the reset)
    or "ok" (nothing burned, or hit lands after the reset, which then comes first).
    """
    try:
        pct, resets = float(pct), float(resets_at)
    except (TypeError, ValueError):
        return "unknown", None
    if resets <= now:
        return "stale", None
    if pct >= 100:
        return "over", None
    elapsed = now - (resets - window)
    if elapsed <= 0:
        return "unknown", None
    if pct <= 0:
        return "ok", None
    hit = now + (100 - pct) * elapsed / pct
    return ("before" if hit < resets else "ok"), hit


def limit_line(pct, resets_at, now, window):
    """(colour, text) for the line under a limit's meter, or None when there is nothing to say."""
    state, hit = forecast(pct, resets_at, now, window)
    if state == "unknown":
        return None
    if state == "over":
        return ERR, "limit reached"
    if state == "stale":
        return DIM, "window has reset since the last update"
    alert = severity(float(pct) / 100)
    if state == "before":
        return (
            alert or WARN
        ), f"on pace to hit the limit at {clock(hit, now)} (before reset)"
    if hit is not None:
        return (
            alert or DIM
        ), f"ok, pace reaches the limit at {clock(hit, now)} (after reset)"
    return (alert or DIM), "ok"


def context_hint(pct):
    """(colour, text) once the context window is 80% used, red from 95%; else None."""
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        return None
    if pct >= 95:
        return ERR, "nearly full: /compact now, or start a fresh session"
    if pct >= 80:
        return WARN, "filling up: /compact soon, or finish this task first"
    return None


def stall_label(age, waiting: bool, in_progress: bool) -> str:
    """WAITING (permission flag up), WORKING (<20s), STALLED (task in progress, >180s), else IDLE."""
    if waiting:
        return "WAITING"
    if age < WORKING_S:
        return "WORKING"
    if in_progress and age > STALLED_S:
        return "STALLED"
    return "IDLE"


def session_rows(entries, own: str, now, limit: int = 5) -> list:
    """Up to `limit` sessions as (sid, label, age, is_own): this one first, then newest first.

    entries: [{"sid", "last_write", "waiting", "in_progress"}]. Sessions untouched for two hours
    drop out, so an abandoned in-progress task does not read STALLED forever.
    """
    live = [e for e in entries if e["sid"] == own or now - e["last_write"] <= RECENT_S]
    live.sort(key=lambda e: (e["sid"] != own, -e["last_write"]))
    rows = []
    for e in live[:limit]:
        age = max(0, now - e["last_write"])
        rows.append(
            (
                e["sid"],
                stall_label(age, e["waiting"], e["in_progress"]),
                age,
                e["sid"] == own,
            )
        )
    return rows


def scan_sessions(cwd: Path) -> list:
    """Sessions of the project at `cwd` for session_rows.

    Reads ~/.claude/projects/<cwd with / and . as ->/<id>.jsonl mtimes and ~/.claude/tasks/<id>/
    mtimes (Claude Code owns both layouts); the permission flag is STATE_DIR/cmode-attention-<id>
    (owner hooks.nix notify-attention.sh).
    """
    out = []
    try:
        files = list(
            (PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", str(cwd))).glob("*.jsonl")
        )
    except OSError:
        return out
    for f in files:
        try:
            last = f.stat().st_mtime
        except OSError:
            continue
        busy, td = False, TASKS_DIR / f.stem
        if td.is_dir():
            for t in td.glob("*.json"):
                try:
                    last = max(last, t.stat().st_mtime)
                    busy = (
                        busy or json.loads(t.read_text()).get("status") == "in_progress"
                    )
                except (OSError, ValueError, AttributeError):
                    continue
        waiting = (STATE_DIR / f"cmode-attention-{f.stem}").exists()
        out.append(
            {"sid": f.stem, "last_write": last, "waiting": waiting, "in_progress": busy}
        )
    return out


STALL_COLOUR = {"WORKING": CYAN, "WAITING": WARN, "STALLED": ERR, "IDLE": DIM}


TIPS = [
    "ctrl+alt+g roblox · ctrl+alt+n normal",
    "ctrl+alt+z maximises a pane, again restores",
    "BRAIN: enter → guide · o obsidian · g graph (project note: its own) · h HUD window · s → claude",
    "TODO: space ticks/folds · d done · tab/g guide · s → claude · b claude backlog (enter launches, k by project/kind)",
    "ARTIFACTS: enter opens (code in an editor) · s → claude · S other session",
]


class StatusApp(PaneApp):
    """Spend, repo state, and the things worth knowing in this repo."""

    TITLE_TEXT = "STATUS"
    POLL = 15.0  # the usage scan reads transcript tails; no need to do it every few seconds

    def signature(self):
        return (time.time() // self.POLL, self.cols())

    def data_time(self):
        lim = real_limits() or {}
        try:
            return lim.get("written_at") or LIMITS_FILE.stat().st_mtime
        except OSError:
            return None

    def build(self):
        now = time.time()
        cwd = Path.cwd()
        state = STATE_DIR / f"claude-mode-{os.environ.get('KITTY_PID', '0')}.state"
        mode = "normal"
        if state.is_file():
            parts = state.read_text(errors="replace").split()
            mode = parts[0] if parts else "normal"

        lim = real_limits() or {}
        rl = lim.get("rate_limits") or {}
        cw = lim.get("context_window") or {}
        widgets = []

        def head(text):
            widgets.append(Static(f"[{LAV}]{text}[/]"))

        def row(label, body):
            widgets.append(Static(f"[{DIM}]{label:<8}[/]{body}"))

        def note(colour, text):
            """A coloured sentence under a row, wrapped to hang under the value column."""
            for ln in wrap_hang(text, self.cols(), 8):
                row("", f"[{colour}]{esc(ln)}[/]")

        # --- the limits Claude actually throttles on ---------------------------
        # These come from the status-line payload, mirrored to limits.json: they exist nowhere
        # else on disk. Without them the pane falls back to rolling windows measured from the
        # transcripts, which are honest but are not the numbers that cut you off.
        head("LIMITS")
        shown = False
        for key, label in (("five_hour", "5 hour"), ("seven_day", "7 day")):
            block = rl.get(key) or {}
            pct = block.get("used_percentage")
            if pct is None:
                continue
            left = until(block.get("resets_at"))
            row(
                label,
                f"{meter(pct, 100)}  [{DIM}]{'resets ' + left if left else ''}[/]",
            )
            pace = limit_line(pct, block.get("resets_at"), now, LIMIT_WINDOWS[key])
            if pace:
                note(*pace)
            shown = True
        if not shown:
            win = usage_windows()
            row("5 hour", f"{toks(win[5])} tok  [{DIM}]measured, limit unknown[/]")
            row("1 hour", f"{toks(win[1])} tok  [{DIM}]measured[/]")
            widgets.append(
                Static(f"  [{WARN}]send a message to refresh the real limits[/]")
            )

        # --- context: used and, as he asked, what is left ---------------------
        # Per-session figures (context, tokens, value) show only when limits.json came from this
        # session; the rate limits above are account-wide and stay.
        mine = limits_are_mine(lim)
        widgets.append(Static(""))
        head("CONTEXT")
        pct = cw.get("used_percentage")
        size = cw.get("context_window_size")
        used = cw.get("total_input_tokens")
        if not mine:
            row("", f"[{DIM}]{NO_SESSION_DATA}[/]")
        elif pct is not None:
            row("window", meter(pct, 100))
            hint = context_hint(pct)
            if hint:
                note(*hint)
        if mine and size and used is not None:
            row(
                "",
                f"{toks(used)} used [{DIM}]·[/] {toks(size - used)} left [{DIM}]of {toks(size)}[/]",
            )
        elif mine and size:
            row("", f"[{DIM}]of {toks(size)}[/]")

        # --- this session, and today across sessions --------------------------
        widgets.append(Static(""))
        head("SESSION")
        sess_tok = lim.get("session_tokens") if mine else None
        if sess_tok:
            row("tokens", f"{toks(sess_tok)}")
        rate = usd_to_eur()
        sess_cost = lim.get("cost_usd") if mine else None
        if sess_cost is not None:
            row("value", f"€{sess_cost * rate:.2f}")
        if not mine:
            row("", f"[{DIM}]{NO_SESSION_DATA}[/]")
        cost_usd, day_tok, sessions = spend_today()
        row(
            "today",
            f"€{cost_usd * rate:.2f} [{DIM}]· {toks(day_tok)} tok · {sessions} sess[/]",
        )
        # Said plainly, because a euro figure next to a percentage reads like a bill: on a
        # subscription nothing here is charged, it is the API-equivalent value of the work.
        widgets.append(Static(f"  [{DIM}]plan-equivalent value, not billed[/]"))

        widgets.append(Static(""))
        head("ACTIVITY")
        own = Path(os.environ.get("CMODE_SESSION_ID", "")).name
        rows = session_rows(scan_sessions(cwd), own, now)
        for sid, label, age, is_own in rows:
            tag = f"  [{LAV}]this session[/]" if is_own else ""
            row(
                "",
                f"[{STALL_COLOUR[label]}]{label:<8}[/]{sid[:8]}  [{DIM}]{ago(age)} ago[/]{tag}",
            )
        if not rows:
            row("", f"[{DIM}]no recent session in this project[/]")

        widgets.append(Static(""))
        head("REPO")
        for key, val in [("dir", cwd.name)] + repo_state(cwd):
            for i, ln in enumerate(wrap_hang(str(val), self.cols(), 8)):
                row(key if i == 0 else "", esc(ln))

        widgets.append(Static(""))
        head("KEYS")
        for tip in TIPS:
            first, *rest = wrap_hang(tip, self.cols())
            widgets.append(
                Static(
                    "\n".join(
                        [f"[{DIM}]·[/] {esc(first)}"] + [f"  {esc(r)}" for r in rest]
                    )
                )
            )
        return widgets, ("STATUS", mode)


# --- council -----------------------------------------------------------------

COUNCIL_STATE = STATE_DIR / "cmode-council.json"


def council_state():
    """(state, why-not): the council file counts only if /council wrote this session's id into it.

    The file is global in STATE_DIR, so an old one from another session would look live.
    """
    if not COUNCIL_STATE.is_file():
        return None, "no council in session — run /council"
    try:
        data = json.loads(COUNCIL_STATE.read_text(errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None, "council state is unreadable"
    sid = os.environ.get("CMODE_SESSION_ID", "")
    if not sid or not isinstance(data, dict) or data.get("session_id") != sid:
        return None, "no council in this session"
    return data, ""


class CouncilApp(PaneApp):
    """The agent roster: who is on the council, and where each one stands."""

    TITLE_TEXT = "COUNCIL"
    POLL = 2.0

    def signature(self):
        return COUNCIL_STATE.stat().st_mtime if COUNCIL_STATE.is_file() else 0

    def build(self):
        data, why = council_state()
        if data is None:
            return [Static(why, classes="empty")], ("COUNCIL", "not sitting")

        agents = data.get("agents", []) or []
        widgets = [
            Static(f"[{DIM}]goal[/]   {str(data.get('goal', ''))[:100]}"),
            Static(""),
        ]
        for a in agents:
            status = a.get("status", "thinking")
            colour = {"done": OK, "blocked": WARN, "working": CYAN}.get(status, DIM)
            widgets.append(
                Static(
                    f"[{colour}]●[/] [b]{a.get('name', '?')}[/b]  [{DIM}]{status}[/]"
                )
            )
            if a.get("stance"):
                widgets.append(Static(f"  [{DIM}]{str(a['stance'])[:110]}[/]"))
        meta = f"round {data.get('round', 0)} · {len(agents)} agents"
        return widgets, ("COUNCIL", meta)


# --- roblox ------------------------------------------------------------------
# Four things have to line up before Claude can touch Studio, and when one is missing the symptom
# is always the same unhelpful "0 tools". `roblox-doctor` reports them on demand; this pane keeps
# them on screen while the work happens, next to the tree Rojo is actually syncing.

VINEGAR = Path(os.environ.get("VINEGAR_ROOT", HOME / ".local/share/vinegar"))
ROJO_PID = STATE_DIR / "cmode-rojo.pid"
ROJO_LOG = STATE_DIR / "cmode-rojo.log"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def procs():
    """Every process as (pid, cmdline). Reading /proc rather than shelling out to pgrep keeps
    this pane free of a procps dependency — and pgrep's own argv matches its own pattern."""
    out = []
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return out
    for p in entries:
        if not p.name.isdigit():
            continue
        try:
            raw = (p / "cmdline").read_bytes()
        except OSError:
            continue  # the process exited between listing and reading
        if raw:
            cmd = raw.replace(b"\0", b" ").decode(errors="replace").strip()
            out.append((int(p.name), cmd))
    return out


def studio_pid():
    """Studio itself, not its browser helpers.

    Every msedgewebview2.exe carries `--webview-exe-name=RobloxStudioBeta.exe`, so a plain name
    match counts four or five Studios and reports one as running after the real one has gone.

    shortcut: machine-wide. Studio runs under Wine, so its cwd and argv say nothing about which
    project it has open; upgrade by reading the place path from its window title or logs.
    """
    for pid, cmd in procs():
        if "RobloxStudioBeta.exe" in cmd and "webview" not in cmd.lower():
            return pid
    return None


def rojo_serve_dir(cmd: str, cwd: str):
    """The project directory a `rojo serve` command line serves, or None if it is not one.

    `rojo serve [PROJECT]`: PROJECT is a file or directory relative to the process cwd, and no
    argument means the cwd. shortcut: the cmdline is split on spaces, so a project path with
    spaces in it never matches; upgrade by splitting /proc/<pid>/cmdline on NULs in procs().
    """
    parts = cmd.split()
    if (
        len(parts) < 2
        or parts[0].rsplit("/", 1)[-1] != "rojo"
        or parts[1] != "serve"
        or not cwd
    ):
        return None
    arg, skip = "", False
    for tok in parts[2:]:
        if skip:
            skip = False
        elif tok in ("--port", "--address"):
            skip = True
        elif not tok.startswith("-"):
            arg = tok
            break
    target = Path(cwd, arg)
    return (target.parent if target.suffix == ".json" else target).resolve()


def rojo_serve(proj):
    """(pid, cwd) of a running `rojo serve` for the Rojo project file `proj`, else (None, "").

    Rojo counts as this project's only if it serves proj's directory; one serving another project
    is not ours, and with no project at all there is nothing for it to belong to.
    """
    if proj is None:
        return None, ""
    for pid, cmd in procs():
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if rojo_serve_dir(cmd, cwd) == proj.parent.resolve():
            return pid, cwd
    return None, ""


def studio_mcp_enabled():
    """True / False / None (never opened the Assistant), from Studio's own settings file.

    "Enable Studio as MCP server" writes ."mcp-server".enabled. The neighbouring `integrations`
    key is a *different* feature — Studio acting as an MCP client — and stays empty with the
    server toggle on, so reading it reports OFF forever.
    """
    base = VINEGAR / "appdata/Roblox/AssistantSettings"
    try:
        files = [f for f in base.iterdir() if f.suffix == ".json"]
    except OSError:
        return None
    for f in files:
        try:
            return bool(
                (json.loads(f.read_text(errors="replace")).get("mcp-server") or {}).get(
                    "enabled"
                )
            )
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
    return None


def rojo_project(start: Path):
    """The Rojo project file governing `start`, searching upward, or None."""
    for d in [start, *start.parents]:
        for name in ("default.project.json", "rojo.project.json"):
            f = d / name
            if f.is_file():
                return f
    return None


# Rojo's naming convention is the only thing that says what a file becomes in the game tree.
def script_kind(f: Path) -> str:
    stem = f.name[: -len(f.suffix)]
    if stem.endswith(".server"):
        return "server"
    if stem.endswith(".client"):
        return "client"
    if stem == "init":
        return "init"
    return "module"


KIND_COLOUR = {"server": WARN, "client": CYAN, "module": DIM, "init": LAV}


class RobloxApp(PaneApp):
    """Studio, its MCP server, Rojo, and the source tree being synced into the game."""

    TITLE_TEXT = "ROBLOX · STUDIO"
    POLL = 3.0
    BINDINGS = PaneApp.BINDINGS + [
        Binding("o", "open_studio", "open studio", show=False),
        Binding("j", "toggle_rojo", "rojo serve", show=False),
        Binding("d", "doctor", "doctor", show=False),
        Binding("s", "send_path", "send path to claude", show=False),
    ]

    def signature(self):
        proj = rojo_project(Path.cwd())
        src = []
        if proj is not None:
            for f in sorted((proj.parent / "src").rglob("*")):
                if f.suffix in (".lua", ".luau") and f.is_file():
                    try:
                        src.append((str(f), f.stat().st_mtime))
                    except OSError:
                        continue
        return (studio_pid(), studio_mcp_enabled(), rojo_serve(proj)[0], tuple(src))

    def build(self):
        sp = studio_pid()
        mcp = studio_mcp_enabled()
        proj = rojo_project(Path.cwd())
        rpid, rcwd = rojo_serve(proj)

        def row(state, label, detail):
            glyph = {
                True: f"[{OK}]●[/]",
                False: f"[{ERR}]○[/]",
                None: f"[{WARN}]◐[/]",
            }[state]
            return Static(f"{glyph} [b]{label:<11}[/b] [{DIM}]{detail}[/]")

        widgets = [
            row(
                sp is not None,
                "studio",
                f"running · pid {sp}" if sp else "not running — press o",
            ),
            row(
                mcp,
                "mcp server",
                {
                    True: "enabled — Claude has Studio's tools",
                    False: "OFF — Assistant (atom icon) ⟩ … ⟩ Manage MCP Servers",
                    None: "never opened the Assistant in Studio",
                }[mcp],
            ),
            row(
                rpid is not None,
                "rojo serve",
                f"pid {rpid} · {rcwd or '?'}" if rpid else "not syncing — press j",
            ),
        ]

        if proj is None:
            widgets.append(
                row(False, "project", f"no Rojo project at or above {Path.cwd()}")
            )
            widgets.append(
                Static(
                    f"\n[{DIM}]`roblox-new <name>` scaffolds one[/]", classes="empty"
                )
            )
            return widgets, ("ROBLOX · STUDIO", "no project")

        root = proj.parent
        try:
            name = json.loads(proj.read_text(errors="replace")).get("name") or root.name
        except (OSError, json.JSONDecodeError, AttributeError):
            name = root.name
        try:
            servers = (
                json.loads((root / ".mcp.json").read_text()).get("mcpServers") or {}
            )
            registered = "Roblox_Studio" in servers
        except (OSError, json.JSONDecodeError, AttributeError):
            registered = False
        note = (
            ".mcp.json registers Roblox_Studio"
            if registered
            else "Roblox_Studio missing from .mcp.json"
        )
        widgets.append(row(registered, "project", f"{name}  ·  {note}"))

        # The tree Rojo syncs. Shown from disk, because disk is the source of truth in a Rojo
        # project — the live DataModel needs the MCP tools, which is Claude's half of this pane.
        tree = Tree(f"[{LAV}]{name}[/]")
        tree.show_root = True
        tree.root.expand()
        total = 0
        src = root / "src"
        groups = {}
        if src.is_dir():
            for f in sorted(src.rglob("*")):
                if f.suffix in (".lua", ".luau") and f.is_file():
                    rel = f.relative_to(src)
                    groups.setdefault(
                        rel.parts[0] if len(rel.parts) > 1 else ".", []
                    ).append(f)
        for key in sorted(groups):
            label = "src" if key == "." else key
            node = tree.root.add(f"[{CYAN}]{label}[/]  [{DIM}]{len(groups[key])}[/]")
            node.expand()
            for f in groups[key]:
                kind = script_kind(f)
                total += 1
                node.add_leaf(f"{f.name}  [{KIND_COLOUR[kind]}]{kind}[/]", data=f)
        if not total:
            widgets.append(Static(f"\n[{DIM}]no Luau under {src}[/]", classes="empty"))
            return widgets, ("ROBLOX · STUDIO", name)

        widgets.append(Static(""))
        widgets.append(tree)
        return widgets, ("ROBLOX · STUDIO", f"{name} · {total} scripts")

    # --- actions ---------------------------------------------------------------

    def _selected(self):
        try:
            node = self.query_one(Tree).cursor_node
        except Exception:
            return None
        data = getattr(node, "data", None) if node is not None else None
        return data if isinstance(data, Path) else None

    def action_send_path(self) -> None:
        """Put the highlighted script's path into Claude's prompt, for Léon to build a line around."""
        f = self._selected()
        if f is None:
            return
        if send_to_claude(f"{f} "):
            self.set_head(self.TITLE_TEXT, f"→ sent {f.name[:28]}")
        else:
            self.set_head(self.TITLE_TEXT, "no session to send to")

    def action_open_studio(self) -> None:
        """Launch Studio. The wrapper refuses a second instance and focuses the first, so this is
        safe to press twice — two Studios in one Wine prefix fight over the plugin lock."""
        bin_ = tool("roblox-studio")
        if not bin_:
            self.set_head(self.TITLE_TEXT, "roblox-studio is not installed")
            return
        try:
            subprocess.Popen(
                [bin_],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            self.set_head(self.TITLE_TEXT, f"could not start Studio: {exc}")
            return
        # The first launch after an update sits on a cold WebView2 cache for about 35 seconds and
        # looks frozen. Say so here, because this is where the key was pressed.
        self.set_head(self.TITLE_TEXT, "starting Studio — give it up to 40s")

    def action_toggle_rojo(self) -> None:
        """Start `rojo serve` for this project, or stop the one this pane started.

        A rojo Léon started himself in another terminal is left alone: a pane keybinding should
        never kill a process it does not own.
        """
        proj = rojo_project(Path.cwd())
        rpid, _ = rojo_serve(proj)
        if rpid is not None:
            mine = ROJO_PID.read_text().strip() if ROJO_PID.is_file() else ""
            if mine != str(rpid):
                self.set_head(
                    self.TITLE_TEXT, f"rojo {rpid} was not started here — left alone"
                )
                return
            try:
                os.kill(rpid, signal.SIGTERM)
            except OSError as exc:
                self.set_head(self.TITLE_TEXT, f"could not stop rojo: {exc}")
                return
            ROJO_PID.unlink(missing_ok=True)
            self.set_head(self.TITLE_TEXT, f"stopped rojo {rpid}")
            return

        if proj is None:
            self.set_head(self.TITLE_TEXT, "no Rojo project here")
            return
        bin_ = tool("rojo")
        if not bin_:
            self.set_head(self.TITLE_TEXT, "rojo is not installed")
            return
        try:
            with ROJO_LOG.open("w") as log:
                child = subprocess.Popen(
                    [bin_, "serve", proj.name],
                    cwd=proj.parent,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as exc:
            self.set_head(self.TITLE_TEXT, f"could not start rojo: {exc}")
            return
        ROJO_PID.write_text(str(child.pid))
        self.set_head(
            self.TITLE_TEXT, f"rojo serve {child.pid} — Studio ⟩ Rojo ⟩ Connect"
        )

    def action_doctor(self) -> None:
        """The full `roblox-doctor` report, which checks things this pane cannot see from here —
        the Wine prefix, StudioMCP.exe, install completeness and the Rojo plugin."""
        bin_ = tool("roblox-doctor")
        if not bin_:
            self.push_screen(
                DetailScreen("roblox-doctor", "not installed — run `nh os switch .`")
            )
            return
        out = run([bin_], timeout=30.0) or "(no output)"
        # The doctor colours its own glyphs with ANSI, which Rich prints literally, and its
        # bracketed hints would be read as Rich markup. Strip one, escape the other, then put the
        # colour back on the two glyphs that carry the meaning.
        body = ANSI.sub("", out).replace("[", r"\[")
        body = body.replace("✓", f"[{OK}]✓[/]").replace("✗", f"[{ERR}]✗[/]")
        self.push_screen(DetailScreen("roblox-doctor", body))


# --- artifacts ---------------------------------------------------------------
# The files a session created or edited, from the index claude-artifact-hook.py fills (owner of the
# `events` table) and claude-artifacts reads. Rows of `claude-artifacts --json` are
# {path, kind, last_ts, edits, sessions, exists}.

ARTIFACT_DB = (
    Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state"))
    / "claude-artifacts"
    / "index.sqlite"
)
KIND_ORDER = ("doc", "page", "image", "data", "nix", "code")
# kinds that open in a text editor: the desktop's default app for them is not an editor
EDITOR_KINDS = ("data", "nix", "code")


def editor_argv(path):
    """argv that opens path in $VISUAL, else $EDITOR, else nvim/vim/nano; None if none is installed."""
    cands = []
    for var in ("VISUAL", "EDITOR"):
        try:
            cands.append(shlex.split(os.environ.get(var, "")))
        except ValueError:
            pass  # unbalanced quote in the variable: try the next one
    cands += [[n] for n in ("nvim", "vim", "nano")]
    for argv in cands:
        exe = argv and tool(argv[0])
        if exe:
            return [exe, *argv[1:], str(path)]
    return None


def artifact_rows(sid: str):
    """This session's files, newest first, or None when the CLI or its index is not there."""
    bin_ = tool("claude-artifacts")
    if not bin_ or not sid:
        return None
    # --all: without it the CLI keeps only the cwd's project, and a session can write anywhere.
    out = run(
        [bin_, "--all", "--session", sid, "--limit", "200", "--json"], timeout=5.0
    )
    try:
        rows = json.loads(out)
    except ValueError:
        return None
    if not isinstance(rows, list):
        return None
    rows = [r for r in rows if isinstance(r, dict) and r.get("path")]
    return sorted(rows, key=lambda r: -(r.get("last_ts") or 0))


def artifact_sessions(own: str) -> list:
    """Other sessions that wrote files, newest first: [(session_id, project, last_ts, files)].

    The CLI's JSON rows carry no session id, so the picker reads the index read-only.
    """
    sql = (
        "SELECT session_id, project, MAX(ts), COUNT(DISTINCT path) FROM events"
        " WHERE COALESCE(session_id, '') NOT IN ('', ?)"
        " GROUP BY session_id ORDER BY MAX(ts) DESC LIMIT 20"
    )
    try:
        con = sqlite3.connect(f"{ARTIFACT_DB.as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            return con.execute(sql, (own,)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []


def artifact_groups(rows) -> list:
    """[(kind, rows)] in KIND_ORDER, unknown kinds last; each group keeps newest first."""
    by = {}
    for r in rows:
        by.setdefault(r.get("kind") or "code", []).append(r)
    kinds = [k for k in KIND_ORDER if k in by] + sorted(
        k for k in by if k not in KIND_ORDER
    )
    return [(k, by[k]) for k in kinds]


def short_path(path: str, base: Path, home: Path = HOME) -> str:
    """Project-relative if under `base`, else ~-relative, else as given."""
    for root, prefix in ((base, ""), (home, "~/")):
        try:
            return prefix + str(Path(path).relative_to(root))
        except ValueError:
            pass
    return path


def wrap_path(text: str, room: int) -> list:
    """Wrap a path at its slashes, so a break never lands inside a name unless it must."""
    room = max(10, room)
    lines, cur = [], ""
    parts = text.split("/")
    for i, part in enumerate(parts):
        tok = part + ("/" if i < len(parts) - 1 else "")
        if cur and len(cur) + len(tok) > room:
            lines.append(cur)
            cur = ""
        cur += tok
        while len(cur) > room:
            lines.append(cur[:room])
            cur = cur[room:]
    return lines + [cur] if cur else lines or [""]


def artifact_item_lines(row, now: float, base: Path, width: int) -> list:
    """`  3m  docs/plan.md`: right-aligned age, wrapped path hanging under the path column."""
    age = ago(now - (row.get("last_ts") or now))
    gone = row.get("exists") is False
    colour = DIM if gone else TEXT
    lines = wrap_path(short_path(row["path"], base), width - 7)
    if gone:
        lines[-1] += " (gone)"
    body = [f"[{colour}]{esc(ln)}[/]" for ln in lines]
    return [f"  [{DIM}]{age:>3}[/]  {body[0]}"] + [f"       {ln}" for ln in body[1:]]


class ArtifactsApp(PaneApp):
    """The files this session wrote, newest first, by kind; open one or send its path to the chat."""

    TITLE_TEXT = "ARTIFACTS"
    POLL = 5.0
    BINDINGS = PaneApp.BINDINGS + [
        Binding("s", "send_path", "send path to claude", show=False),
        Binding("S", "cycle_session", "other session", show=False),
    ]

    async def on_mount(self) -> None:
        self._pick = None  # None = this session, else another session's id
        self._rows = []
        self._newest = None
        await super().on_mount()

    def signature(self):
        stamps = [
            p.stat().st_mtime
            for p in (ARTIFACT_DB, ARTIFACT_DB.with_name(ARTIFACT_DB.name + "-wal"))
            if p.exists()
        ]
        return (self._pick, max(stamps, default=0), self.cols())

    def data_time(self):
        return self._newest

    def _list_index(self):
        try:
            return self.query_one(ListView).index
        except Exception:
            return None

    def _cursor_row(self):
        idx = self._list_index()
        return (
            self._rows[idx] if idx is not None and 0 <= idx < len(self._rows) else None
        )

    def build(self):
        own = os.environ.get("CMODE_SESSION_ID", "")
        sid = self._pick or own
        cur = self._cursor_row()
        self._keep = cur[:2] if cur else None
        self._rows, self._newest = [], None
        if not sid:
            return [Static(no_tasks_msg(), classes="empty")], (self.TITLE_TEXT, "idle")
        if not tool("claude-artifacts"):
            return [Static("claude-artifacts is not installed", classes="empty")], (
                self.TITLE_TEXT,
                "error",
            )
        rows = artifact_rows(sid)
        if rows is None:
            return [
                Static(
                    "no artifact index yet, it fills as Claude writes files",
                    classes="empty",
                )
            ], (
                self.TITLE_TEXT,
                "empty",
            )
        widgets = []
        meta = f"{len(rows)} files"
        if self._pick:
            info = next((x for x in artifact_sessions(own) if x[0] == self._pick), None)
            title = Path(info[1]).name if info else self._pick[:8]
            when = f" · {ago(time.time() - info[2])} ago" if info else ""
            widgets += [
                Static(
                    f"[{LAV}]other session[/]  {esc(title)}{when}  [{DIM}]S next[/]"
                ),
                Static(""),
            ]
            meta = f"{title} · {len(rows)} files"
        if not rows:
            widgets.append(
                Static("no files written in this session yet", classes="empty")
            )
            return widgets, (self.TITLE_TEXT, meta)
        self._newest = max((r.get("last_ts") or 0) for r in rows) or None
        now, base, items, first = time.time(), Path.cwd(), [], True
        for kind, group in artifact_groups(rows):
            self._rows.append(("head", kind, group))
            items.append(
                ListItem(
                    Label(f"[{CYAN}][b]{esc(kind)}[/b][/]  [{DIM}]{len(group)}[/]"),
                    classes="grp first" if first else "grp",
                )
            )
            first = False
            for r in group:
                self._rows.append(("item", r["path"], r))
                lines = artifact_item_lines(r, now, base, self.cols())
                items.append(ListItem(Label("\n".join(lines))))
        widgets.append(ListView(*items))
        return widgets, (self.TITLE_TEXT, meta)

    async def after_build(self) -> None:
        try:
            lv = self.query_one(ListView)
        except Exception:
            return
        lv.focus()  # the list is rebuilt on every change, and a fresh one starts unfocused
        for i, row in enumerate(self._rows):
            if self._keep is not None and row[:2] == self._keep:
                lv.index = i
                return

    def _item(self):
        row = self._cursor_row()
        return row[2] if row is not None and row[0] == "item" else None

    def on_list_view_selected(self, event) -> None:
        """Enter opens code, nix and data in an editor window, the rest with the desktop's default app."""
        r = self._item()
        if r is None:
            return
        if not os.path.exists(r["path"]):
            self.set_head(self.TITLE_TEXT, "file is gone")
            return
        argv = editor_argv(r["path"]) if r.get("kind") in EDITOR_KINDS else None
        if argv:
            ok = open_window(argv, Path(r["path"]).parent)
            self.set_head(
                self.TITLE_TEXT,
                f"{'opened' if ok else 'could not open'} {Path(r['path']).name[:28]}",
            )
            return
        opener = tool("xdg-open")
        if not opener:
            self.set_head(self.TITLE_TEXT, "xdg-open is not installed")
            return
        try:
            subprocess.Popen(
                [opener, r["path"]],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return
        self.set_head(self.TITLE_TEXT, f"opened {Path(r['path']).name[:28]}")

    def action_send_path(self) -> None:
        r = self._item()
        if r is None:
            return
        if send_to_claude(f"{r['path']} "):
            self.set_head(self.TITLE_TEXT, f"→ sent {Path(r['path']).name[:24]}")
        else:
            self.set_head(self.TITLE_TEXT, "no session to send to")

    async def action_cycle_session(self) -> None:
        """This session, then each other session that has artifacts, then back."""
        own = os.environ.get("CMODE_SESSION_ID", "")
        ids = [None] + [x[0] for x in artifact_sessions(own)]
        if len(ids) == 1:
            self.set_head(self.TITLE_TEXT, "no other session has artifacts")
            return
        self._pick = ids[
            (ids.index(self._pick) + 1) % len(ids) if self._pick in ids else 0
        ]
        await self.refresh_pane(force=True)


# --- sites -------------------------------------------------------------------
# Is each Blitsol domain up, how fast, and when does its certificate run out. Checks run from this
# laptop only: a snapshot. Visits come from Cloudflare's own per-host counts (check_traffic).

DEFAULT_SITES = ["blitsol.com", "blitsol.nl", "blitsolhq.com", "koro.blitsol.com"]
SITE_TIMEOUT = 5.0
SITE_REDIRECTS = 3
SITE_TTL = 600.0  # 144 GETs/day per host; 60 s inflated Cloudflare page views (~600+/day from 2026-12-10)
SLOW_MS = 1500
TLS_WARN_DAYS = 14
TLS_DOWN_DAYS = 3
HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
SITES_NOTE = (
    "checks run from this laptop: a snapshot, cannot alert when the laptop is off"
)
NO_TOKEN_NOTE = (
    "visits need a Cloudflare read-only token (not set up): "
    "MY TODO, guide cloudflare-analytics-token"
)
TRAFFIC_NOTE = (
    "visits = arrivals from outside the site by known browsers, estimated by Cloudflare from "
    "samples; bots that pose as one still count, this pane's checks do not. page script = visits that ran "
    "Cloudflare's JavaScript, the closest to real people"
)
CF_API = "https://api.cloudflare.com/client/v4"
CF_TOKEN_FILE = Path(
    os.environ.get("CMODE_CF_TOKEN_FILE") or "/run/agenix/cloudflare-analytics-token"
)
TRAFFIC_TTL = 900.0


def sites_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
    return base / "cmode" / "sites.txt"


def load_sites(path=None) -> list:
    """Hostnames from sites.txt (one per line, # comments); the Blitsol four when it is missing.

    A hostname ends up in a URL, so anything that is not a plain hostname is dropped.
    """
    try:
        text = (path or sites_path()).read_text(errors="replace")
    except OSError:
        return list(DEFAULT_SITES)
    hosts = []
    for line in text.splitlines():
        h = line.split("#", 1)[0].strip().lower()
        if HOSTNAME.match(h) and h not in hosts:
            hosts.append(h)
    return hosts


def classify(status, latency_ms, tls_days) -> str:
    """up / warn / down. Unknown values (None) never raise a level on their own, except status."""
    if status is None or status >= 500:
        return "down"
    if tls_days is not None and tls_days < TLS_DOWN_DAYS:
        return "down"
    if status >= 400:
        return "warn"
    if latency_ms is not None and latency_ms > SLOW_MS:
        return "warn"
    if tls_days is not None and tls_days < TLS_WARN_DAYS:
        return "warn"
    return "up"


def fmt_age(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


def tls_days_left(not_after: str, now: float = None) -> int:
    """Whole days until a getpeercert() notAfter string; negative once expired."""
    end = ssl.cert_time_to_seconds(not_after)
    return int((end - (time.time() if now is None else now)) // 86400)


def describe_error(exc) -> str:
    """The reason a check failed, in a few words."""
    if isinstance(exc, urllib.error.HTTPError):
        if 300 <= exc.code < 400:
            return "too many redirects"
        return f"HTTP {exc.code}"
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(reason, ssl.SSLError):
        return (
            "TLS error: "
            + (getattr(reason, "verify_message", None) or str(reason))[:60]
        )
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    return (str(reason) or type(reason).__name__)[:60]


class _CappedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = (
        SITE_REDIRECTS  # followed hops; the next one raises HTTPError(3xx)
    )


def make_opener(*handlers):
    return urllib.request.build_opener(_CappedRedirects, *handlers)


def peer_tls_days(host: str, timeout: float = SITE_TIMEOUT):
    """Days left on the certificate the host serves on :443, or None when it cannot be read."""
    try:
        with socket.create_connection((host, 443), timeout=timeout) as raw:
            with ssl.create_default_context().wrap_socket(
                raw, server_hostname=host
            ) as tls:
                return tls_days_left(tls.getpeercert()["notAfter"])
    except (OSError, ssl.SSLError, KeyError, ValueError):
        return None


def check_site(host: str, opener=None, tls_fn=peer_tls_days) -> dict:
    """One HTTPS GET (5s, at most 3 redirects) plus the certificate's days left. Never raises."""
    url = f"https://{host}/"
    req = urllib.request.Request(url, headers={"User-Agent": "cmode-sites/1"})
    res = {
        "host": host,
        "status": None,
        "ms": None,
        "redirect": "",
        "tls_days": None,
        "error": "",
        "at": time.time(),
    }
    t0 = time.monotonic()
    try:
        with (opener or make_opener()).open(req, timeout=SITE_TIMEOUT) as r:
            res["status"] = r.status
            res["redirect"] = r.geturl() if r.geturl() != url else ""
    except urllib.error.HTTPError as e:
        res["error"] = describe_error(e)
        if not 300 <= e.code < 400:
            res["status"] = e.code
    except Exception as e:  # a pane must never die on an odd failure
        res["error"] = describe_error(e)
    res["ms"] = round((time.monotonic() - t0) * 1000)
    try:
        res["tls_days"] = tls_fn(host)
    except Exception:
        pass
    return res


class SiteChecker:
    """Results cached for `ttl` seconds, refreshed in a pool (max 4 at once); never blocks the UI."""

    def __init__(self, check=check_site, ttl=SITE_TTL, workers=4, clock=time.time):
        self.check, self.ttl, self.clock = check, ttl, clock
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        self.lock = threading.Lock()
        self.results = {}
        self.pending = {}

    def _run(self, host):
        try:
            res = self.check(host)
        except Exception as e:
            res = {
                "host": host,
                "status": None,
                "ms": None,
                "redirect": "",
                "tls_days": None,
                "error": describe_error(e),
                "at": self.clock(),
            }
        with self.lock:
            self.results[host] = res

    def poll(self, hosts) -> dict:
        """The latest result per host (absent while the first check runs); starts stale ones."""
        with self.lock:
            for h in hosts:
                f = self.pending.get(h)
                if f is not None and not f.done():
                    continue
                r = self.results.get(h)
                if r is None or self.clock() - r["at"] >= self.ttl:
                    self.pending[h] = self.pool.submit(self._run, h)
            return {h: self.results[h] for h in hosts if h in self.results}

    def wait(self):
        concurrent.futures.wait(list(self.pending.values()))

    def invalidate(self):
        with self.lock:
            self.results.clear()


def cf_call(path: str, body=None) -> dict:
    """One Cloudflare API call with the read-only token; raises on HTTP and on GraphQL errors."""
    req = urllib.request.Request(
        CF_API + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {CF_TOKEN_FILE.read_text().strip()}",
            "Content-Type": "application/json",
            "User-Agent": "cmode-sites/1",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        res = json.load(r)
    if res.get("errors"):
        raise RuntimeError(res["errors"][0].get("message", "Cloudflare error"))
    return res


def traffic_query(host: str, now: float) -> str:
    """GraphQL for one host. `host` passed HOSTNAME, so it is safe inside the quotes."""

    def when(older, newer):
        a, b = (
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - d * 86400))
            for d in (older, newer)
        )
        return f'datetime_geq: "{a}", datetime_lt: "{b}"'

    def group(alias, older, newer, fields, limit=1, pages=True):
        only = (
            ', edgeResponseStatus: 200, edgeResponseContentTypeName: "html"'
            ', userAgentBrowser_neq: "Unknown", userAgentBrowser_notlike: "%Bot%"'
        )
        return (
            f"{alias}: httpRequestsAdaptiveGroups(limit: {limit}, orderBy: [count_DESC], filter: "
            f'{{{when(older, newer)}, requestSource: "eyeball", clientRequestHttpHost: "{host}"'
            f"{only if pages else ''}}}) {{ {fields} }}"
        )

    zone = " ".join(
        [
            group("all", 1, 0, "count", pages=False),
            group("day", 1, 0, "sum { visits }"),
            group("week", 7, 0, "sum { visits }"),
            group("before", 14, 7, "sum { visits }"),
            group("days", 7, 0, "sum { visits } dimensions { date }", 8),
            group("pages", 7, 0, "count dimensions { clientRequestPath }", 3),
            group("countries", 7, 0, "count dimensions { clientCountryName }", 3),
        ]
    )
    script = (
        f'script: rumPageloadEventsAdaptiveGroups(limit: 1, filter: {{{when(7, 0)}, requestHost: "{host}"}})'
        " { sum { visits } }"
    )
    return (
        "query($zone: string!, $account: string!) { viewer { "
        f"zones(filter: {{zoneTag: $zone}}) {{ {zone} }} "
        f"accounts(filter: {{accountTag: $account}}) {{ {script} }} }} }}"
    )


def check_traffic(host: str, call=cf_call) -> dict:
    """Visits, trend, top pages and countries for one host. SiteChecker catches what this raises.

    The source is replaceable: fmt_traffic reads only this dict (Umami follows). None = no data.
    """
    now = time.time()
    zones = call("/zones?per_page=50")["result"]
    zone = max(
        (z for z in zones if host == z["name"] or host.endswith("." + z["name"])),
        key=lambda z: len(z["name"]),
        default=None,
    )
    if zone is None:
        raise RuntimeError("the token cannot see this domain")
    ids = {"zone": zone["id"], "account": zone["account"]["id"]}
    view = call("/graphql", {"query": traffic_query(host, now), "variables": ids})["data"]["viewer"]
    z, acc = view["zones"][0], view["accounts"][0]

    def visits(rows):
        return rows[0]["sum"]["visits"] if rows else None

    per_day = {r["dimensions"]["date"]: r["sum"]["visits"] for r in z["days"]}
    dates = [time.strftime("%Y-%m-%d", time.gmtime(now - d * 86400)) for d in range(6, -1, -1)]
    return {
        "host": host,
        "source": "Cloudflare",
        "error": "",
        "at": now,
        "requests": z["all"][0]["count"] if z["all"] else None,
        "day": visits(z["day"]),
        "week": visits(z["week"]),
        "before": visits(z["before"]),
        "days": [per_day.get(d, 0) for d in dates],
        "pages": [(r["dimensions"]["clientRequestPath"], r["count"]) for r in z["pages"]],
        "countries": [(r["dimensions"]["clientCountryName"], r["count"]) for r in z["countries"]],
        "script": visits(acc["script"]),
    }


def sparkline(values) -> str:
    top = max(values, default=0)
    return "".join("▁▂▃▄▅▆▇█"[round(7 * v / top) if top else 0] for v in values)


def fmt_traffic(t, now: float) -> str:
    """The visits lines under one domain; t is None while its first query runs."""
    if t is None:
        return f"  [{DIM}]visits loading…[/]"
    if t["error"]:
        return f"  [{WARN}]visits: {_esc(t['error'])}[/]"

    def num(n):
        return "no data" if n is None else f"{n:,}"

    def top(pairs):
        return " · ".join(f"{_esc(str(k)[:32])} {n:,}" for k, n in pairs)

    asof = f"{t['source']}, {fmt_age(now - t['at'])}"
    total = f"all requests 24h, bots included: {num(t['requests'])}"
    if t["week"] is None:
        return f"  visits 7d: no data\n  [{DIM}]{total} · {asof}[/]"
    trend = ""
    if t["before"]:
        trend = f" ({(t['week'] - t['before']) / t['before']:+.0%} on the week before)"
    return "\n".join(
        [
            f"  visits 24h [b]{num(t['day'])}[/b] · 7d [b]{num(t['week'])}[/b]{trend}"
            f"  [{CYAN}]{sparkline(t['days'])}[/]",
            f"  [{DIM}]page loads 7d: {top(t['pages'])}[/]",
            f"  [{DIM}]by country 7d: {top(t['countries'])}[/]",
            f"  [{DIM}]page script 7d: {num(t['script'])} · {total} · {asof}[/]",
        ]
    )


def _esc(text: str) -> str:
    return text.replace("[", r"\[")  # Rich would read [..] as markup


def fmt_site(res, now: float) -> str:
    """Two lines of Rich markup for one domain; res is None while its first check runs."""
    if res is None:
        return f"[{DIM}]●  checking…[/]"
    level = classify(res["status"], res["ms"], res["tls_days"])
    colour = {"up": OK, "warn": WARN, "down": ERR}[level]
    host = _esc(res["host"])
    code = str(res["status"]) if res["status"] else "---"
    ms = f"{res['ms']} ms" if res["status"] else "--"
    d = res["tls_days"]
    tls = "TLS --" if d is None else ("TLS expired" if d < 0 else f"TLS {d}d")
    head = f"[{colour}]●[/] [b]{host:<18}[/b] {code:<4} {ms:>8}  {tls}"
    if level == "down":
        head += f"  [{ERR}]DOWN {_esc(res['error'] or 'check failed')}[/]"
    tail = f"checked {fmt_age(now - res['at'])}"
    if res["redirect"]:
        tail += f" · → {_esc(res['redirect'])}"
    return f"{head}\n  [{DIM}]{tail}[/]"


class SitesApp(PaneApp):
    """Up/down, latency, TLS days left and visits for each domain in sites.txt."""

    TITLE_TEXT = "SITES"
    POLL = 5.0
    checker = None
    traffic = None

    async def action_force(self) -> None:
        if self.checker:
            self.checker.invalidate()
        if self.traffic:
            self.traffic.invalidate()
        await super().action_force()

    def build(self):
        if self.checker is None:
            self.checker = SiteChecker()
        hosts = load_sites()
        if not hosts:
            return [Static(f"no domains in {sites_path()}", classes="empty")], (
                "SITES",
                "",
            )
        got = self.checker.poll(hosts)
        has_token = CF_TOKEN_FILE.is_file()
        if has_token and self.traffic is None:
            self.traffic = SiteChecker(check_traffic, ttl=TRAFFIC_TTL)
        visits = self.traffic.poll(hosts) if has_token else {}
        now = time.time()
        widgets = []
        for h in hosts:
            text = fmt_site(got.get(h), now)
            if has_token:
                text += "\n" + fmt_traffic(visits.get(h), now)
            widgets += [Static(text), Static("")]
        note = TRAFFIC_NOTE if has_token else NO_TOKEN_NOTE
        widgets.append(Static(f"[{DIM}]{SITES_NOTE}; {note}[/]"))
        down = sum(
            1
            for r in got.values()
            if classify(r["status"], r["ms"], r["tls_days"]) == "down"
        )
        return widgets, (
            "SITES",
            f"{len(got) - down} up · {down} down" if got else "checking",
        )


# --- sessions: every open Claude session, "safe to close", restore after a crash --------------
# `cmode sessions` lists, `save` runs from the claude-sessions timer (modes.nix), `restore` reopens.
# Interfaces (owner Claude Code): ~/.claude/sessions/<pid>.json, one per live process, and the
# transcripts ~/.claude/projects/*/<id>.jsonl. "safe to close" is the only promise here, so every
# doubt (unknown status, unreadable repo, missing transcript) is a reason against it.
# It only reports: nothing in this section closes or signals a session.

SESSIONS_DIR = CLAUDE_DIR / "sessions"
OPEN_FILE = (
    Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state"))
    / "claude-sessions/open.json"
)
PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
MEMINFO = Path("/proc/meminfo")
KEEP_LOST_S = 7 * 86400
SUBAGENT_S = 120  # a subagent transcript written this recently counts as running
RESTORE_LIMIT = 4
RESTORE_FLOOR = (
    6 * 2**30
)  # stays free: many sessions at once have OOM-killed the desktop
RESTORE_EACH = 2 * 2**30  # an idle session grows to about 1.9 GB
# flags `resume` replays; a variadic flag only keeps its first value (cmode passes one)
VALUE_FLAGS = (
    "--model",
    "--settings",
    "--mcp-config",
    "--permission-mode",
    "--name",
    "--tools",
    "--allowedTools",
    "--disallowedTools",
    "--append-system-prompt",
    "--add-dir",
    "--agent",
)


def proc_stat(pid):
    """(ppid, start time) of a live process, or None."""
    try:
        fields = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[1]), fields[19]
    except (OSError, IndexError, ValueError):
        return None


def proc_argv(pid) -> list:
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [a.decode(errors="replace") for a in raw.split(b"\0")[:-1]]


def cgroup_of(pid) -> str:
    return (PROC / str(pid) / "cgroup").read_text().strip().split(":", 2)[2]


def proc_name(pid) -> str:
    try:
        return (PROC / str(pid) / "comm").read_text().strip()
    except OSError:
        argv = proc_argv(pid)
        return Path(argv[0]).name if argv else str(pid)


def live_sessions():
    """(registry entries whose process still runs, session ids left behind by a dead one)."""
    live, stale = [], set()
    for f in SESSIONS_DIR.glob("*.json"):
        try:
            r = json.loads(f.read_text())
            pid, sid = int(r["pid"]), str(r["sessionId"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        st = proc_stat(pid)
        # procStart: the pid may belong to another program by now
        if st and st[1] == str(r.get("procStart", st[1])):
            live.append(r)
        else:
            stale.add(sid)
    return live, stale - {r["sessionId"] for r in live}


def transcript_files(sid: str):
    """(main transcript or None, subagent transcripts)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
        return None, []
    main_file = next(iter(PROJECTS_DIR.glob(f"*/{sid}.jsonl")), None)
    return main_file, list(PROJECTS_DIR.glob(f"*/{sid}/subagents/**/*.jsonl"))


def transcript_facts(main_file, subagents) -> dict:
    """What the conversation left open, and which files its edit tools wrote.

    shortcut: files changed through Bash are not seen; only Edit/Write calls and the session's
    own folder lead to a repo check.
    """
    edited, calls, last_text, waiting_prompt, wake, cron = (
        set(),
        {},
        "",
        False,
        0.0,
        False,
    )
    failed = False
    for f in [main_file, *subagents]:
        own = f == main_file
        with open(f, errors="replace") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                    content = row["message"]["content"]
                    kind = row["type"]
                except (ValueError, KeyError, TypeError):
                    continue
                if kind not in ("user", "assistant"):
                    continue  # other row types repeat earlier messages
                if isinstance(content, str):
                    content = [{"type": "text", "text": content}]
                main_line = own and not any(
                    row.get(k) for k in ("isSidechain", "isMeta", "isCompactSummary")
                )
                if main_line and kind == "assistant":
                    failed = bool(row.get("isApiErrorMessage"))
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    name, inp = part.get("name"), part.get("input") or {}
                    if part.get("type") == "tool_use":
                        if name in ("Edit", "Write", "NotebookEdit"):
                            path = inp.get("file_path") or inp.get("notebook_path")
                            if path:
                                edited.add(path)
                    if not main_line:
                        continue
                    if part.get("type") == "tool_use":
                        calls[part.get("id")] = name
                        waiting_prompt = False
                        if name == "ScheduleWakeup":
                            wake = 0.0
                            if not inp.get("stop"):
                                stamp = str(row.get("timestamp") or "")[:19]
                                when = time.time()
                                if stamp:  # UTC, "2026-12-31T18:00:00"
                                    when = calendar.timegm(
                                        time.strptime(stamp, "%Y-%m-%dT%H:%M:%S")
                                    )
                                wake = when + float(inp.get("delaySeconds") or 3600)
                        cron = (cron or name == "CronCreate") and name != "CronDelete"
                    elif part.get("type") == "tool_result":
                        calls.pop(part.get("tool_use_id"), None)
                    elif part.get("type") == "text" and kind == "assistant":
                        last_text, waiting_prompt = part.get("text", ""), False
                    elif part.get("type") == "text" and kind == "user":
                        text = part.get("text", "").lstrip()
                        if not text.startswith(
                            ("<command-", "<local-command", "Caveat:")
                        ):
                            waiting_prompt = True
    paragraphs = last_text.strip().split("\n\n")
    return {
        "edited": edited,
        "pending": bool(calls),
        "unanswered": waiting_prompt,
        # a question is often followed by a recommendation, so not only the last paragraph
        "asked": any("?" in p for p in paragraphs[-3:]),
        "failed": failed,
        "scheduled": cron or wake > time.time(),
    }


def checked(cmd, cwd):
    """stdout lines, or None when the command failed: unlike run(), "" never stands for both."""
    try:
        out = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.splitlines() if out.returncode == 0 else None


def repo_of(path):
    """The repo root holding `path` (which may no longer exist), or None."""
    p = Path(path)
    for d in (p, *p.parents):
        if (d / ".jj").exists() or (d / ".git").exists():
            return d
    return None


def repo_work(root: Path) -> list:
    """Reasons the repo at `root` holds work that is not safely away; [] when it is all pushed."""
    if (root / ".jj").exists():
        jj = [tool("jj") or "jj", "log", "--no-graph", "-T", 'commit_id ++ "\\n"', "-r"]
        dirty = checked(jj + ["@ ~ empty()"], root)
        # every head, not only this line: a session may have left work on another branch
        ahead = checked(
            jj + ["(remote_bookmarks()..visible_heads()) ~ empty() ~ @"], root
        )
        stash = []
    else:
        git = [tool("git") or "git", "--no-optional-locks"]
        dirty = checked(git + ["status", "--porcelain"], root)
        ahead = checked(
            git + ["log", "--format=%H", "HEAD", "--branches", "--not", "--remotes"],
            root,
        )
        stash = checked(git + ["stash", "list"], root)
    short = str(root).replace(str(HOME), "~", 1)
    if dirty is None or ahead is None or stash is None:
        return [f"could not check {short}"]
    out = []
    if dirty:
        out.append(f"uncommitted changes in {short}")
    if ahead:
        out.append(f"{len(ahead)} unpushed commit{'s' * (len(ahead) > 1)} in {short}")
    if stash:
        out.append(f"{len(stash)} stash entries in {short}")
    return out


def session_processes(pid: int):
    """(a shell command still runs, names of other processes closing would stop, its cgroup)."""
    parents = {}
    for p in PROC.glob("[0-9]*"):
        st = proc_stat(p.name)
        if st:
            parents[int(p.name)] = st[0]

    def chain(q):
        seen = []
        while q in parents and q not in seen:
            seen.append(q)
            q = parents[q]
        return seen

    below = {q for q in parents if q != pid and pid in chain(q)}
    try:
        cg = cgroup_of(pid)
        # only a terminal's own scope says "started from here"; a shared one holds the desktop
        if not re.fullmatch(r"kitty-[\d-]+\.scope", Path(cg).name):
            cg = ""
        scope = set()
        if cg:
            scope = {
                int(x)
                for x in (CGROUP / cg.lstrip("/") / "cgroup.procs").read_text().split()
            }
    except (OSError, IndexError, ValueError):
        cg, scope = "", set()
    running = any(
        "shell-snapshots" in " ".join(proc_argv(q)) for q in (below | scope) - {pid}
    )
    others = scope - below - set(chain(pid))
    names = sorted({proc_name(q) for q in others if proc_argv(q)})
    return running, names, cg


def window_workspace(pid: int, clients: list, name: str):
    """Hyprland workspace of the terminal window running `pid`, or None rather than a guess."""
    q = pid
    while q > 1:
        mine = [
            c for c in clients if c.get("pid") == q and c.get("class") != "cmode-dash"
        ]
        if mine:
            # one kitty process can own several windows: the title carries the session name
            if len(mine) > 1:
                mine = [
                    c for c in mine if name and str(c.get("title", "")).endswith(name)
                ]
            return mine[0]["workspace"]["name"] if len(mine) == 1 else None
        st = proc_stat(q)
        q = st[0] if st else 0
    return None


def hypr_clients() -> list:
    try:
        return json.loads(
            "\n".join(checked([tool("hyprctl") or "hyprctl", "clients", "-j"], None))
        )
    except (TypeError, ValueError):
        return []


def session_report(r: dict, clients: list, repos: dict, now: float) -> dict:
    """One row of `cmode sessions`; `blockers` empty is what "safe to close" means."""
    sid, pid, cwd = str(r["sessionId"]), int(r["pid"]), Path(r.get("cwd") or "/")
    blockers = []
    flag = (STATE_DIR / f"cmode-attention-{sid}").exists()
    status = r.get("status")
    main_file, subagents = transcript_files(sid)
    facts = {"edited": set()}
    if main_file:
        try:
            facts = transcript_facts(main_file, subagents)
        except (OSError, ValueError, TypeError, AttributeError):
            blockers.append("could not read its transcript")
    elif r.get("promptedAt"):
        blockers.append(
            "no transcript saved, so its work cannot be checked or reopened"
        )

    if flag or status == "waiting":
        blockers.append("waiting for your answer to a prompt")
    elif status != "idle":
        blockers.append("still working")
    if facts.get("asked"):
        blockers.append("its last message asks you a question")
    if facts.get("pending"):
        blockers.append("a tool call has no result yet")
    if facts.get("unanswered"):
        blockers.append("your last message has no reply")
    if facts.get("failed"):
        blockers.append("it stopped on an error, so the work may be half done")
    if facts.get("scheduled"):
        blockers.append("it has a scheduled wake-up")
    try:
        if any(now - f.stat().st_mtime < SUBAGENT_S for f in subagents):
            blockers.append("a subagent is still writing")
        for t in (TASKS_DIR / sid).glob("*.json"):
            if json.loads(t.read_text()).get("status") == "in_progress":
                blockers.append("a task is still marked in progress")
                break
    except (OSError, ValueError, AttributeError):
        blockers.append("could not read its tasks")

    running, others, cg = session_processes(pid)
    if running:
        blockers.append("a command is still running")
    if others:
        blockers.append("closing may stop: " + ", ".join(others))
    opened = set()
    for w in clients if cg else []:
        try:
            theirs = cgroup_of(w["pid"])
        except (OSError, IndexError, KeyError):
            continue
        if theirs == cg and w.get("class") not in ("kitty", "cmode-dash"):
            opened.add(str(w.get("class")))
    if opened:
        blockers.append("closing may also close " + ", ".join(sorted(opened)))

    # the session's own folder, then every repo its edit tools wrote into
    roots = [repo_of(cwd)]
    roots += [
        repo_of(p) for p in sorted(facts["edited"]) if not p.startswith("/tmp/claude-")
    ]
    for root in dict.fromkeys(x for x in roots if x):
        if root not in repos:
            repos[root] = repo_work(root)
        blockers += repos[root]

    if flag or status == "waiting" or facts.get("asked"):
        state = "waiting for you"
    else:
        state = "idle" if status == "idle" else "working"
    name = str(r.get("name") or sid[:8])
    return {
        "sid": sid,
        "project": (roots[0] or cwd).name,
        "task": name,
        "state": state,
        "cwd": str(cwd),
        "workspace": window_workspace(pid, clients, name),
        "blockers": blockers,
    }


def load_open() -> dict:
    """The saved set; a damaged file is moved aside, not silently overwritten."""
    try:
        data = json.loads(OPEN_FILE.read_text())
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    OPEN_FILE.replace(OPEN_FILE.with_suffix(".damaged"))
    return {}


def write_open(data: dict) -> None:
    OPEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OPEN_FILE.with_suffix(f".{os.getpid()}")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())  # this file exists for the case where the power goes
    tmp.replace(OPEN_FILE)


def merge_open(
    saved: dict, alive: dict, stale: set, boot: str, desktop: str, now: float
) -> dict:
    """The next saved set. A vanished session is kept as lost when it looks like a crash.

    Closed on purpose: its registry file is gone, the machine and desktop are the same, and it
    left alone. shortcut: two closed within one save interval count as a crash; restore then
    offers them again, which costs less than losing one. One session killed by itself can be
    forgotten when another one starts before the next save (a start deletes dead registry files).
    """
    pids = {e["pid"] for e in alive.values()}  # /clear and /resume keep the process
    gone = {
        sid: e
        for sid, e in saved.items()
        if sid not in alive
        and not e.get("lost_at")
        and not (e.get("boot") == boot and e.get("pid") in pids)
    }
    out = {
        sid: e
        for sid, e in saved.items()
        if sid not in alive and e.get("lost_at") and now - e["lost_at"] < KEEP_LOST_S
    }
    for sid, e in gone.items():
        restarted = e.get("boot") != boot or bool(
            desktop and e.get("desktop") != desktop
        )
        if restarted or sid in stale or len(gone) >= 2:
            out[sid] = {**e, "lost_at": now}
    for sid, e in alive.items():
        workspace = e.get("workspace") or saved.get(sid, {}).get("workspace")
        out[sid] = {
            **e,
            "workspace": workspace,
            "boot": boot,
            "desktop": desktop,
            "lost_at": None,
        }
    return out


def replay_flags(argv: list) -> list:
    """The launch flags worth repeating on resume; the prompt and an old --resume are dropped."""
    out, rest = [], iter(argv[1:])
    for a in rest:
        if a in VALUE_FLAGS:
            out += [a, next(rest, "")]
        elif a == "--strict-mcp-config":
            out.append(a)
    return out


def sessions_save() -> dict:
    live, stale = live_sessions()
    clients = hypr_clients()
    alive = {}
    for r in live:
        # `claude -p` and background workers are not windows to reopen
        if r.get("kind") != "interactive" or r.get("entrypoint") != "cli":
            continue
        pid = int(r["pid"])
        alive[r["sessionId"]] = {
            "pid": pid,
            "cwd": r.get("cwd"),
            "name": r.get("name") or "",
            "workspace": window_workspace(pid, clients, r.get("name") or ""),
            "flags": replay_flags(proc_argv(pid)),
        }
    try:
        boot = BOOT_ID.read_text().strip()
    except OSError:
        boot = ""
    data = merge_open(
        load_open(),
        alive,
        stale,
        boot,
        os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""),
        time.time(),
    )
    write_open(data)
    return data


def mem_available() -> int:
    try:
        return int(re.search(r"MemAvailable:\s+(\d+)", MEMINFO.read_text())[1]) * 1024
    except (OSError, TypeError, ValueError):
        return 0


def restore_budget(available: int, limit: int) -> int:
    return max(0, min(limit, (available - RESTORE_FLOOR) // RESTORE_EACH))


def wait_alive(sid: str, seconds: float = 40) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if any(r["sessionId"] == sid for r in live_sessions()[0]):
            return True
        time.sleep(1)
    return False


def sessions_restore(limit: int, dry: bool) -> int:
    saved = sessions_save()  # first: after a crash the timer may not have run yet
    lost = sorted(
        ((sid, e) for sid, e in saved.items() if e.get("lost_at")),
        key=lambda x: -x[1]["lost_at"],
    )
    todo = []
    for sid, e in lost:
        label = f"{e.get('name') or sid} ({sid[:8]})"
        if not transcript_files(sid)[0]:
            print(f"skipped, no transcript to resume: {label}")
        elif not Path(e.get("cwd") or "/nonexistent").is_dir():
            print(f"skipped, folder is gone: {label} {e.get('cwd')}")
        else:
            todo.append((sid, e, label))
    if not todo:
        print("nothing to restore")
        return 0
    budget = restore_budget(mem_available(), limit)
    if dry:
        for sid, e, label in todo:
            print(
                f"would open: {label}  {e['cwd']}  workspace {e.get('workspace') or '?'}"
            )
        print(f"{min(budget, len(todo))} of {len(todo)} fit now")
        return 0
    opened = 0
    for sid, e, label in todo[:budget]:
        if mem_available() < RESTORE_FLOOR + RESTORE_EACH:
            break
        ws = str(e.get("workspace") or "")
        rule = f"[workspace {ws} silent] " if re.fullmatch(r"[\w:.-]+", ws) else ""
        cmd = [sys.executable, os.path.abspath(__file__), "sessions", "resume", sid]
        line = rule + shlex.join(["kitty", "--directory", e["cwd"], *cmd])
        done = checked([tool("hyprctl") or "hyprctl", "dispatch", "exec", line], None)
        if done is None or not wait_alive(sid):
            print(f"did not come up, stopping here: {label}")
            return 1
        opened += 1
        print(f"opened: {label}  workspace {ws or '?'}")
    if len(todo) > opened:
        print(
            f"{len(todo) - opened} left (memory and a limit of {limit} at a time): run it again"
        )
    return 0


def sessions_resume(sid: str) -> int:
    """Run inside the restored window: become `claude --resume` with the saved flags."""
    e = load_open().get(sid)
    if not e:
        print(f"no saved session {sid}", file=sys.stderr)
        return 1
    # inherited markers turn transcript saving off
    for k in list(os.environ):
        if k.startswith("CLAUDE_CODE") or k == "CLAUDECODE":
            del os.environ[k]
    os.chdir(e["cwd"])
    claude = tool("claude") or "claude"
    os.execv(claude, ["claude", *e.get("flags", []), "--resume", sid])


def sessions_list() -> int:
    live, _ = live_sessions()
    clients, repos, now = hypr_clients(), {}, time.time()
    mine = os.environ.get("CLAUDE_CODE_SESSION_ID")
    rows = [session_report(r, clients, repos, now) for r in live]
    rows.sort(key=lambda x: (x["project"].lower(), x["task"].lower()))
    safe = sum(not x["blockers"] for x in rows)
    print(f"{len(rows)} open Claude sessions, {safe} safe to close\n")
    for x in rows:
        you = "  (this one)" if x["sid"] == mine else ""
        where = f"workspace {x['workspace']}" if x["workspace"] else "workspace ?"
        print(f"{x['project']}  ·  {x['task']}  ·  {x['state']}  ·  {where}{you}")
        if x["blockers"]:
            print("    keep open: " + "\n               ".join(x["blockers"]))
        else:
            print("    safe to close")
    running = {r["sessionId"] for r in live}
    lost = [
        sid for sid, e in load_open().items() if e.get("lost_at") and sid not in running
    ]
    if lost:
        print(
            f"\n{len(lost)} lost in a crash and not open: `cmode sessions restore` reopens them"
        )
    return 0


def sessions_main(args: list) -> int:
    ap = argparse.ArgumentParser(prog="cmode sessions")
    ap.add_argument(
        "action",
        nargs="?",
        default="list",
        choices=["list", "save", "restore", "resume"],
    )
    ap.add_argument("sid", nargs="?", help="resume only: the session id")
    ap.add_argument(
        "-n", "--dry-run", action="store_true", help="restore: only say what would open"
    )
    ap.add_argument(
        "--limit", type=int, default=RESTORE_LIMIT, help="restore: most to open at once"
    )
    a = ap.parse_args(args)
    if a.action == "save":
        sessions_save()
        return 0
    if a.action == "restore":
        return sessions_restore(a.limit, a.dry_run)
    if a.action == "resume":
        return sessions_resume(a.sid or "")
    return sessions_list()


# --- entry -------------------------------------------------------------------

APPS = {
    "tasks": TasksApp,
    "brain": BrainApp,
    "todo": TodoApp,
    "status": StatusApp,
    "artifacts": ArtifactsApp,
    "council": CouncilApp,
    "roblox": RobloxApp,
    "sites": SitesApp,
}


def main() -> int:
    if sys.argv[1:2] == ["sessions"]:  # it has its own actions and flags
        return sessions_main(sys.argv[2:])
    ap = argparse.ArgumentParser(
        prog="cmode", description="dashboard panes for Claude Code modes"
    )
    ap.add_argument(
        "pane",
        choices=sorted(APPS) + ["lint-backlog", "sessions", "unattended"],
        help="which pane to run",
    )
    ap.add_argument("--json", action="store_true", help="required by `unattended`")
    args = ap.parse_args()
    if args.json != (args.pane == "unattended"):
        ap.error("`unattended` and --json go together")
    if args.pane == "unattended":
        return unattended()
    if args.pane == "lint-backlog":
        return lint_backlog()
    APPS[args.pane]().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
