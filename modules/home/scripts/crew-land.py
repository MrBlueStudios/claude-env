#!/usr/bin/env python3
"""Find and land the away runs' auto/* branches: fast-forward main and push, never force.

    crew-land list [ROOT...]          # every auto/* branch not in main (default: ~/Projects, /etc/nixos)
    crew-land show REPO BRANCH        # its commits, diffstat and the report line that names it
    crew-land land REPO BRANCH        # fast-forward main to BRANCH, push main to origin
    crew-land --self-test             # offline, on throwaway repos with a local bare origin

`land` refuses (exit 1) unless main and origin/main are both ancestors of BRANCH, so it only
ever fast-forwards; it pushes with a plain refspec, so the remote refuses anything else too.
Local main then moves by a fast-forward merge in the worktree that has it checked out, or by a
compare-and-swap `git update-ref` when none has (a jj-colocated repo, whose HEAD is detached;
jj imports the moved ref on its next command).
"""

import os
import subprocess
import sys

REPORTS = os.path.expanduser("~/Projects/crew-vault/docs/superpowers/reports")
SKIP = {"node_modules", ".git", ".jj", ".direnv", "result", "target", "dist", "build"}


def git(repo, *a, check=False):
    r = subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(
            f"crew-land: git {' '.join(a)} failed in {repo}: {r.stderr.strip()}"
        )
    return r


def out(repo, *a):
    return git(repo, *a).stdout.rstrip()


def is_ancestor(repo, a, b):
    return git(repo, "merge-base", "--is-ancestor", a, b).returncode == 0


def main_of(repo):
    return next(
        (
            b
            for b in ("main", "master")
            if git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + b).returncode
            == 0
        ),
        None,
    )


def repos(roots, depth=3):
    """Every directory with a .git folder (worktrees, with a .git file, share their repo's refs)."""
    found = []
    for root in roots:
        root = os.path.expanduser(root)
        for d, subdirs, _ in os.walk(root):
            if os.path.isdir(os.path.join(d, ".git")):
                found.append(d)
            if d[len(root) :].count(os.sep) >= depth:
                subdirs.clear()
            subdirs[:] = sorted(
                s for s in subdirs if s not in SKIP and not s.startswith(".")
            )
    return found


def branches(repo):
    """{auto/* name: commit id}. jj bookmarks in a jj-colocated repo, since one made in a second jj
    workspace never becomes a git ref; git branches elsewhere. Reads never snapshot a working copy."""
    if os.path.isdir(os.path.join(repo, ".jj")):
        t = 'if(!remote && normal_target, name ++ "\\t" ++ normal_target.commit_id() ++ "\\n")'
        cmd = ["jj", "-R", repo, "--ignore-working-copy", "bookmark", "list", "--quiet", "-T", t, 'glob:"auto/*"']
        lines = subprocess.run(cmd, capture_output=True, text=True).stdout
    else:
        lines = out(repo, "for-each-ref", "--format=%(refname:short)\t%(objectname)", "refs/heads/auto/")
    return dict(line.split("\t") for line in lines.splitlines() if "\t" in line)


def pending(repo):
    """[(branch, commits ahead, landable, [pending branches it contains])] for one repo."""
    m, ids = main_of(repo), branches(repo)
    if not m:
        return []
    ahead = {b: int(out(repo, "rev-list", "--count", f"{m}..{c}") or 0) for b, c in ids.items()}
    live = sorted(b for b in ids if ahead[b])
    return [(b, ahead[b], is_ancestor(repo, m, ids[b]), [o for o in live if o != b and is_ancestor(repo, ids[o], ids[b])]) for b in live]


def report_line(branch, reports=REPORTS):
    """The first line of the branch's run report that names it (auto/<date>-<name> -> <date>-<name>.md)."""
    f = os.path.join(reports, branch.removeprefix("auto/") + ".md")
    if not os.path.exists(f):
        return "no report"
    with open(f, errors="replace") as h:
        hit = next((line.strip() for line in h if branch in line), None)
    return f"{f}: {hit}" if hit else f"{f} (does not name the branch)"


def show(repo, branch, reports=REPORTS):
    m, tip = main_of(repo), branches(repo).get(branch, branch)
    return "\n".join(
        [
            out(repo, "log", "--oneline", "--no-decorate", f"{m}..{tip}"),
            out(repo, "diff", "--stat", f"{m}...{tip}"),
            report_line(branch, reports),
        ]
    )


def land(repo, branch):
    """Fast-forward main to branch and push it; (exit code, message)."""
    m = main_of(repo)
    if not m:
        return 1, f"{repo}: no main or master branch"
    tip = branches(repo).get(branch) or out(repo, "rev-parse", "--verify", "-q", branch + "^{commit}")
    if not tip:
        return 1, f"{repo}: no branch {branch}"
    if not is_ancestor(repo, m, tip):
        return (
            1,
            f"refused: {m} is not an ancestor of {branch}; rebase {branch} onto {m} first",
        )
    if git(repo, "remote", "get-url", "origin").returncode:
        return 1, f"refused: {repo} has no origin"
    f = git(repo, "fetch", "-q", "origin", m)
    if f.returncode:
        return 1, f"refused: could not fetch origin/{m}: {f.stderr.strip()}"
    if not is_ancestor(repo, "FETCH_HEAD", tip):
        return (
            1,
            f"refused: origin/{m} has commits {branch} lacks; pull {m} and rebase {branch} first",
        )
    p = git(
        repo, "push", "origin", f"{tip}:refs/heads/{m}"
    )  # no '+', no --force: fast-forward or nothing
    if p.returncode:
        return 1, f"push refused, nothing changed locally: {p.stderr.strip()}"
    old = out(repo, "rev-parse", m)
    wt = next(
        (
            block.split("\n")[0][9:]
            for block in out(repo, "worktree", "list", "--porcelain").split("\n\n")
            if f"branch refs/heads/{m}" in block
        ),
        None,
    )
    if wt:
        r = git(wt, "merge", "--ff-only", "-q", tip)
    else:
        r = git(repo, "update-ref", "refs/heads/" + m, tip, old)
    if r.returncode:
        return (
            1,
            f"pushed, but local {m} did not move ({r.stderr.strip()}); run `git merge --ff-only {tip[:12]}` on {m}",
        )
    return 0, f"landed {branch} ({tip[:12]}) on {m} and pushed"


# ── self-test ─────────────────────────────────────────────────────────────────────────────────


def self_test():
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="crew-land-test-")
    os.environ.update(
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@t",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@t",
    )
    calls, real = [], subprocess.run

    def spy(cmd, **kw):
        calls.append(cmd)
        return real(cmd, **kw)

    subprocess.run = spy
    try:

        def commit(repo, name):
            with open(os.path.join(repo, name), "w") as f:
                f.write(name)
            git(repo, "add", name, check=True)
            git(repo, "commit", "-qm", name, check=True)

        def fresh(name):
            origin, repo = (
                os.path.join(tmp, name + ".git"),
                os.path.join(tmp, "Projects", name),
            )
            git(tmp, "init", "-q", "--bare", "-b", "main", origin, check=True)
            git(tmp, "clone", "-q", origin, repo, check=True)
            git(repo, "checkout", "-qb", "main")
            commit(repo, "base")
            git(repo, "push", "-q", "origin", "main", check=True)
            git(repo, "checkout", "-qb", "auto/2026-12-08-a")
            commit(repo, "a1")
            git(repo, "checkout", "-qb", "auto/2026-12-08-b")
            commit(repo, "b1")
            git(repo, "checkout", "-q", "main")
            return origin, repo

        origin, repo = fresh("r")
        os.makedirs(os.path.join(tmp, "reports"))
        with open(os.path.join(tmp, "reports", "2026-12-08-b.md"), "w") as f:
            f.write("# b\n\nBranch: auto/2026-12-08-b, 1 commit\n")

        assert repos([os.path.join(tmp, "Projects")]) == [repo], repos([tmp])
        got = pending(repo)
        assert got == [
            ("auto/2026-12-08-a", 1, True, []),
            ("auto/2026-12-08-b", 2, True, ["auto/2026-12-08-a"]),
        ], got
        s = show(repo, "auto/2026-12-08-b", os.path.join(tmp, "reports"))
        assert (
            "b1" in s
            and "a1" in s
            and "2 files changed" in s
            and "Branch: auto/2026-12-08-b, 1 commit" in s
        ), s
        assert (
            report_line("auto/2026-12-08-a", os.path.join(tmp, "reports"))
            == "no report"
        )

        # main checked out with an unrelated uncommitted file: fast-forward keeps it
        with open(os.path.join(repo, "mine.txt"), "w") as f:
            f.write("Léon's")
        code, msg = land(repo, "auto/2026-12-08-b")
        tip = out(repo, "rev-parse", "auto/2026-12-08-b")
        assert (
            code == 0
            and out(origin, "rev-parse", "main") == tip
            and out(repo, "rev-parse", "main") == tip
        ), msg
        assert os.path.exists(os.path.join(repo, "mine.txt")) and os.path.exists(
            os.path.join(repo, "b1")
        )
        assert pending(repo) == [], pending(repo)

        # refuse: main moved on, so main is not an ancestor; nothing is pushed
        git(repo, "checkout", "-qb", "auto/2026-12-08-c")
        commit(repo, "c1")
        git(repo, "checkout", "-q", "main")
        commit(repo, "main2")
        before = out(origin, "rev-parse", "main")
        code, msg = land(repo, "auto/2026-12-08-c")
        assert (
            code == 1
            and "not an ancestor" in msg
            and out(origin, "rev-parse", "main") == before
        ), msg

        # refuse: origin/main has a commit the branch lacks
        origin2, repo2 = fresh("r2")
        other = os.path.join(tmp, "other")
        git(tmp, "clone", "-q", origin2, other, check=True)
        commit(other, "theirs")
        git(other, "push", "-q", "origin", "main", check=True)
        code, msg = land(repo2, "auto/2026-12-08-a")
        assert code == 1 and "origin/main has commits" in msg, msg

        # main not checked out anywhere: the ref moves by compare-and-swap
        git(repo2, "checkout", "-q", "--detach")
        git(other, "reset", "-q", "--hard", "HEAD~1")
        git(origin2, "update-ref", "refs/heads/main", out(repo2, "rev-parse", "main"))
        code, msg = land(repo2, "auto/2026-12-08-a")
        assert code == 0 and out(repo2, "rev-parse", "main") == out(
            repo2, "rev-parse", "auto/2026-12-08-a"
        ), msg

        # jj-colocated: the moved ref is main for jj too
        if shutil.which("jj"):
            os.environ.update(JJ_CONFIG=os.path.join(tmp, "jj.toml"), JJ_USER="t", JJ_EMAIL="t@t")
            open(os.environ["JJ_CONFIG"], "w").close()
            origin3, repo3 = fresh("r3")
            subprocess.run(["jj", "git", "init", "--colocate"], cwd=repo3, capture_output=True, check=True)
            # a bookmark made in a second jj workspace is never a git ref; it is still found and landed
            ws = os.path.join(tmp, "r3-ws")
            jj = lambda *a, cwd=ws: subprocess.run(["jj", *a], cwd=cwd, capture_output=True, text=True, check=True)  # noqa: E731
            jj("workspace", "add", ws, cwd=repo3)
            jj("new", "auto/2026-12-08-b")
            open(os.path.join(ws, "j1"), "w").close()
            jj("commit", "-m", "j1")
            jj("bookmark", "create", "auto/2026-12-08-j", "-r", "@-")
            assert git(repo3, "rev-parse", "--verify", "-q", "auto/2026-12-08-j").returncode, "test setup: the bookmark became a git ref"
            got = [(b, n, ok) for b, n, ok, _ in pending(repo3)]
            assert ("auto/2026-12-08-j", 3, True) in got, got
            code, msg = land(repo3, "auto/2026-12-08-j")
            jj_main = jj("log", "--no-graph", "-r", "main", "-T", "commit_id", cwd=repo3).stdout  # the colocated workspace imports the moved ref
            assert code == 0 and jj_main == out(origin3, "rev-parse", "main") == branches(repo3)["auto/2026-12-08-j"], (msg, jj_main)

        # never force: no push carried --force, -f or a '+' refspec
        pushes = [c for c in calls if "push" in c]
        assert pushes and not [
            c
            for c in pushes
            if {"--force", "-f", "--force-with-lease"} & set(c)
            or any(a.startswith("+") for a in c)
        ], pushes
    finally:
        subprocess.run = real
        shutil.rmtree(tmp, ignore_errors=True)
    print("self-test ok")
    return 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv[:1] == ["list"]:
        for repo in repos(argv[1:] or ["~/Projects", "/etc/nixos"]):
            for b, n, ok, has in pending(repo):
                print(
                    f"{repo}\t{b}\t{n} commit(s)\t{'landable' if ok else 'main is not an ancestor'}"
                    + (f"\tcontains {', '.join(has)}" if has else "")
                )
        return 0
    if argv[:1] in (["show"], ["land"]) and len(argv) == 3:
        repo = os.path.expanduser(argv[1])
        if argv[0] == "show":
            print(show(repo, argv[2]))
            return 0
        code, msg = land(repo, argv[2])
        print(msg, file=sys.stderr if code else sys.stdout)
        return code
    print(__doc__.strip(), file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
