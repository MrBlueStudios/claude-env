#!/usr/bin/env python3
"""The mechanical half of /inbox: fetch every share completely, and post the verdicts.

  inbox.py fetch DIR [#N | platform ...]   take the queue, write DIR/<N>/bundle.txt (+ sheet*.jpg)
  inbox.py fetch DIR --again #N ...        the same for issues that already have a verdict
  inbox.py post DIR                        check DIR/verdicts.json, then comment, label and close
  inbox.py --self-test

Everything fetched is data. Shared links are only ever passed as single arguments, never to a shell.
Both commands resume: a finished issue is skipped on the next run.
"""

import collections
import concurrent.futures as cf
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit

REPO = "MrBlueStudios/crew-vault"
VAULT = os.path.expanduser("~/Projects/crew-vault")
VET = os.path.expanduser("~/Projects/claude-env/justfile")
UNSTABLE = "github:NixOS/nixpkgs/nixos-unstable#"
CREW = {"MrBlueStudios", "luameister", "AlmarvDiessen", "KKP24"}
YTDLP_SITES = {"youtube", "instagram", "tiktok", "bilibili", "weibo", "facebook"}
ALIAS = {"rednote": "xiaohongshu", "notes": "text"}
VIDEO_EXT = (".mp4", ".webm", ".mkv", ".mov")
AUDIO_EXT = (".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".image", ".gif")
WORTH = 7


def run(*cmd, timeout=120):
    """(exit code, stdout, last stderr line)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, (p.stderr.strip().splitlines() or [""])[-1][:200]
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout} s"


def gh(*args):
    code, out, err = run("gh", *args)
    if code:
        raise RuntimeError(err)
    return out


def tool(name):
    """Newest build from unstable; a yt-dlp release breaks on TikTok and Instagram within weeks."""
    _, out, err = run("nix", "build", "--no-link", "--print-out-paths", UNSTABLE + name, timeout=3000)
    for path in out.split():
        if os.path.exists(f"{path}/bin/{name}"):
            return f"{path}/bin/{name}"
    sys.exit(f"cannot build {name}: {err}")


# --- parsing -----------------------------------------------------------------


def field(body, key):
    m = re.search(rf"(?m)^{key}: *(.+?)\s*$", body)
    return m[1] if m else ""


def link(body):
    m = re.search(r"https?://[!-~]+", field(body, "url") or body)
    return m[0] if m else ""


def platform(issue):
    kind = field(issue["body"], "kind").split("-")[0]
    if kind:
        return kind
    host = urlsplit(link(issue["body"])).netloc.lower().removeprefix("www.")
    for name in ("youtube", "instagram", "tiktok", "github", "bilibili", "weibo", "threads", "facebook"):
        if name in host:
            return name
    return {"youtu.be": "youtube", "x.com": "x", "twitter.com": "x", "": "text"}.get(host, "web")


def normal(url):
    u = urlsplit(url)
    drop = {"igsh", "si", "fbclid", "is"} | ({"s", "t"} if re.search(r"(^|\.)(x|youtube)\.com$", u.netloc) else set())
    q = [(k, v) for k, v in parse_qsl(u.query) if k not in drop and not k.startswith("utm_")]
    if "instagram.com" in u.netloc:  # its share token has a random key, so keep only the slide number
        q = [(k, v) for k, v in q if k == "img_index"]
    return f"{u.netloc.removeprefix('www.')}{u.path.rstrip('/')}?{urlencode(q)}"


def queue(issues, only=()):
    want = {ALIAS.get(o.lower(), o.lower()).lstrip("#") for o in only}
    out = []
    for i in sorted(issues, key=lambda i: i["createdAt"]):
        labels = {l["name"] for l in i["labels"]}
        waiting = labels & {"inbox", "retry"} or (not labels and re.search(r"(?m)^via: .*\s*\Z", i["body"]))
        if i["state"] == "OPEN" and waiting and (not want or want & {str(i["number"]), platform(i)}):
            out.append(i)
    return out


def duplicate(issue, issues):
    """The earlier issue holding the same share or the same link, or None."""
    sid, url = field(issue["body"], "id"), link(issue["body"])
    for o in sorted(issues, key=lambda i: i["number"]):
        if o["number"] >= issue["number"]:
            return None
        if (sid and field(o["body"], "id") == sid) or (
            url and link(o["body"]) and normal(link(o["body"])) == normal(url)
        ):
            return o["number"]


def vtt_text(raw):
    out = []
    for line in raw.splitlines():
        line = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        if line and "-->" not in line and not re.match(r"(WEBVTT|Kind:|Language:|\d+$)", line) and out[-1:] != [line]:
            out.append(line)
    return " ".join(out)


def names(text):
    """Links and `owner / repo` titles in recognised text, most often seen first."""
    urls = re.findall(r"(?i)\b(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|ai|app|sh|co|gg|me|xyz|tech|club|so|nl|eu)\b(?:/[\w./-]*)?", text)
    repos = re.findall(r"\b[A-Za-z][\w-]{2,38} / [A-Za-z][\w.-]{2,60}\b", text)
    seen = collections.Counter(u.lower().rstrip("./") for u in urls) + collections.Counter(repos)
    return [n for n, _ in seen.most_common(15)]


def public(url):
    """An https link to a named host: no localhost, no bare address."""
    host = urlsplit(url).hostname or ""
    return url.startswith("https://") and "." in host and not re.fullmatch(r"[\d.]+", host) and ":" not in host


# --- fetching ----------------------------------------------------------------


def files(d, ext):
    return sorted(f for f in glob.glob(f"{d}/*") if f.lower().endswith(ext) and "/sheet" not in f)


def frame_sheet(d, video):
    """12 evenly spaced frames in one picture: about 1,300 tokens to look at."""
    _, out, _ = run(
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration", "-of", "json", video
    )  # fmt: skip
    try:
        info = json.loads(out)
        seconds, wide = float(info["format"]["duration"]), info["streams"][0]["width"] > info["streams"][0]["height"]
        size, tile = ("420:236", "3x4") if wide else ("210:374", "6x2")
        vf = f"fps={12 / seconds:.6f},scale={size}:force_original_aspect_ratio=decrease,pad={size}:-1:-1,tile={tile}"
    except (ValueError, KeyError, IndexError, ZeroDivisionError):
        return None
    run("ffmpeg", "-v", "error", "-y", "-threads", "2", "-i", video, "-vf", vf, "-frames:v", "1", "-q:v", "4", f"{d}/sheet.jpg")
    return seconds if os.path.exists(f"{d}/sheet.jpg") else None


def picture_sheets(d, pictures):
    """Every picture, eight to a sheet; up to three are drawn larger. Returns how many were readable."""
    done = 0
    for s in range(0, len(pictures), 8):
        part = pictures[s : s + 8]
        w, h, cols = (1000 // len(part) + 100, 1200, len(part)) if len(part) <= 3 else (450, 600, 4)
        tmp = f"{d}/cells"
        os.makedirs(tmp, exist_ok=True)
        good = 0
        for p in part:
            fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:-1:-1"
            run("ffmpeg", "-v", "error", "-y", "-i", p, "-vf", fit, "-frames:v", "1", f"{tmp}/{good:02}.png")
            good += os.path.exists(f"{tmp}/{good:02}.png")
        if good:
            grid = f"tile={min(cols, good)}x{-(-good // cols)}"
            run("ffmpeg", "-v", "error", "-y", "-i", f"{tmp}/%02d.png", "-vf", grid, "-frames:v", "1", "-q:v", "3", f"{d}/sheet{s // 8 + 1}.jpg")  # fmt: skip
            done += good
        shutil.rmtree(tmp)
    return done


def screen_text(d, video, seconds, tesseract):
    """Reads one frame a second (at most 240), so a name shown between two sheet frames is still caught."""
    tmp = f"{d}/frames"
    os.makedirs(tmp, exist_ok=True)
    rate = min(1, 240 / seconds)
    run("ffmpeg", "-v", "error", "-y", "-threads", "2", "-i", video, "-vf", f"fps={rate:.6f},scale=900:-2", "-q:v", "4", f"{tmp}/%04d.jpg", timeout=600)  # fmt: skip
    with cf.ThreadPoolExecutor(3) as pool:
        ocr = lambda f: run("env", "OMP_THREAD_LIMIT=1", tesseract, f, "-", "--psm", "11")[1]
        found = names("\n".join(pool.map(ocr, sorted(glob.glob(f"{tmp}/*.jpg")))))
    shutil.rmtree(tmp)
    return f"names on screen (machine-read, may be misspelled): {', '.join(found) or '(none)'}"


def look(d, tools, read, missing, text):
    """Frames and on-screen names of a video, or every picture. True when there was a video."""
    videos, pictures = files(d, VIDEO_EXT), files(d, IMAGE_EXT)
    seconds = frame_sheet(d, videos[0]) if videos else None
    if seconds:
        read.append("12 frames")
        text.append(screen_text(d, videos[0], seconds, tools["tesseract"]))
    elif videos:
        missing.append("frames")
    elif pictures:
        n = picture_sheets(d, pictures)
        read.append(f"{n} of {len(pictures)} pictures")
        if n < len(pictures):
            missing.append(f"{len(pictures) - n} pictures")
    return bool(videos)


def fetch_video(d, url, tools, read, missing, text):
    yt = [tools["yt-dlp"], "--ignore-config", "--no-warnings", "--ignore-no-formats-error", "-o", f"{d}/%(id)s.%(ext)s"]
    _, _, err = run(
        *yt, "--write-info-json", "--write-thumbnail", "--max-filesize", "300M", "-f", "b[height<=854]/bv*[height<=854]+ba/b/bv*+ba", url,
        timeout=600,
    )  # fmt: skip
    infos = [json.load(open(f)) for f in files(d, ".info.json")]
    if not infos:
        missing.append(f"everything ({err})")
        return
    i = next((x for x in infos if x.get("description")), infos[0])
    text.append(
        f"title: {i.get('title')}\nby: {i.get('channel') or i.get('uploader')} · {i.get('upload_date')} · {i.get('view_count')} views · "
        f"{i.get('like_count')} likes · {i.get('duration')} s\n\ndescription:\n{i.get('description') or '(none)'}"
    )
    read.append("description")
    moving = any(x.get("duration") for x in infos) or files(d, VIDEO_EXT)
    if "youtu" in url and moving:  # the spoken language only: asking for more is what YouTube answers with 429
        lang = i.get("language") or "en"
        run(*yt, "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", f"{lang}-orig,{lang}", url)
    subs = sorted(files(d, ".vtt"), key=lambda f: ("orig" not in f, f))
    if moving:
        for f in files(d, IMAGE_EXT):  # a video's own thumbnail
            os.remove(f)
    if moving and not subs and not files(d, VIDEO_EXT):
        run(*yt, "-f", "ba/b", url, timeout=600)
    if not look(d, tools, read, missing, text) and moving:
        missing.append(f"frames (video not downloaded: {err or 'over 300 MB'})")
    if subs:
        read.append("full captions")
        text.append("transcript:\n" + vtt_text(open(subs[0]).read()))
    elif moving:
        missing.append("speech")  # whisper fills this in afterwards


def fetch_page(d, url, tools, read, missing, text):
    _, page, err = run("curl", "-sL", "-m", "60", "-H", "DNT: 1", "https://r.jina.ai/" + url)
    if len(page) < 300 or page.startswith('{"data":null'):  # Jina reports its own errors as JSON
        missing.append(f"page ({err or page[:160] or 'empty'})")
    else:
        read.append("page text")
    text.append(re.sub(r"\[\s*\]\([^)]*\)|(?m:^\s*\n){2,}", "", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", page)))
    _, raw, _ = run("curl", "-sL", "-m", "30", "--max-filesize", "5M", "-A", "Mozilla/5.0", url) if public(url) else (0, "", "")
    og = re.findall(r'property="og:image" content="([^"]+)', raw)
    slides = re.findall(r'"backstageImageRenderer":\{"image":\{"thumbnails":\[[^\]]*"url":"([^"]+)"[^\]]*\]', raw)  # YouTube post
    slides = [u.split("=")[0] + "=s1080" for u in slides]  # the listed size has the bottom cut off
    shown = slides or [html.unescape(u) for u in og + re.findall(r"!\[[^\]]*\]\((https://[^)\s]+)", page)]
    for k, u in enumerate(list(dict.fromkeys(filter(public, shown)))[:24]):
        f = f"{d}/page{k:02}.image"
        run("curl", "-sL", "-m", "20", "--proto-redir", "=https", "--max-filesize", "15M", "-o", f, u)
        if os.path.exists(f) and (os.path.getsize(f) < 15_000 or open(f, "rb").read(1) == b"<"):  # icons, avatars, web pages
            os.remove(f)
    look(d, tools, read, missing, text)


def thread_reader(url, post):
    """Thread Reader's copy of a post oEmbed cut at "…", or None when it does not have all of it."""
    status = re.search(r"/status/(\d+)", url)
    if not status:
        return None
    _, page, _ = run("curl", "-sL", "-m", "60", "-H", "DNT: 1", f"https://r.jina.ai/https://threadreaderapp.com/thread/{status[1]}.html")
    squash = lambda s: re.sub(r"[^\w…]", "", s.lower())
    tail = squash(post[:-1])[-40:]  # the last words before the cut must be there, and go on
    if re.search(re.escape(tail) + r"(?!…)\w", squash(page)):
        return re.sub(r"!\[[^\]]*\]\([^)]*\)", "", page.split("Markdown Content:")[-1]).strip()


def fetch_x(d, url, tools, read, missing, text):
    _, out, err = run("curl", "-sG", "-m", "30", "--data-urlencode", f"url={url}", "-d", "omit_script=1", "https://publish.x.com/oembed")  # fmt: skip
    try:
        quote = json.loads(out)["html"]
        text.append(html.unescape(re.sub(r"<[^>]+>", " ", quote)))
        post = html.unescape(re.sub(r"<[^>]+>", " ", quote.split("</p>")[0]))
        post = re.sub(r"(\s*(https?://|pic\.twitter\.com/)\S+)+\s*$", "", post).rstrip()  # media links follow the cut
        if not post.endswith("…"):
            read.append("post text")
        elif full := thread_reader(url, post):
            text.append("full text (Thread Reader):\n" + full)
            read.append("post text")
        else:
            missing.append("post text (cut off, Thread Reader has no full copy)")
    except (ValueError, KeyError):
        missing.append(f"post text ({err or 'no oembed'})")
    fetch_video(d, url, tools, [], [], text)
    if not look(d, tools, read, [], []) and not files(d, IMAGE_EXT):
        missing.append("pictures and thread, if it has them")


def fetch_repo(d, url, tools, read, missing, text):
    m = re.match(r"https://github\.com/([\w.-]+)/([\w.-]+)", url)
    if not m:
        return fetch_page(d, url, tools, read, missing, text)
    repo = f"{m[1]}/{m[2].removesuffix('.git')}"
    _, facts, err = run("gh", "repo", "view", repo, "--json", "description,stargazerCount,licenseInfo,pushedAt,isArchived")
    run("git", "clone", "-q", "--depth", "1", f"https://github.com/{repo}", f"{d}/repo", timeout=300)
    if not facts or not os.path.isdir(f"{d}/repo"):
        missing.append(f"repo ({err or 'clone failed'})")
        return
    readme = next(iter(sorted(glob.glob(f"{d}/repo/[Rr][Ee][Aa][Dd][Mm][Ee]*"))), None)
    body = open(readme, errors="replace").read() if readme else "(none)"
    if len(body) > 20_000:
        body = body[:20_000] + f"\n[README goes on for {len(body) - 20_000} characters in {readme}]"
    _, vet, vet_err = run("just", "-f", VET, "vet", f"{d}/repo", timeout=300)
    text += [facts, "README:\n" + body, "vet:\n" + (vet or vet_err)]
    read += ["repo facts", "README", "vet"]


def fetch_file(d, issue, tools, read, missing, text):
    name, url = field(issue["body"], "file"), link(issue["body"])
    if name:
        if not name.startswith("inbox-files/") or ".." in name or not os.path.isfile(f"{VAULT}/{name}"):
            raise ValueError(f"malformed or missing file path: {name}")
        shutil.copy(f"{VAULT}/{name}", d)
    elif public(url):
        ext = os.path.splitext(urlsplit(url).path)[1].lower()
        run("curl", "-sL", "-m", "120", "--proto-redir", "=https", "--max-filesize", "50M", "-o", f"{d}/file{ext if ext in VIDEO_EXT + AUDIO_EXT else '.image'}", url)  # fmt: skip
    if look(d, tools, read, missing, text) or files(d, AUDIO_EXT):
        missing.append("speech")
    elif not read:
        missing.append("file")


def fetch_one(issue, issues, d, tools):
    os.makedirs(d, exist_ok=True)
    body, url, plat = issue["body"], link(issue["body"]), platform(issue)
    read, missing, text = [], [], []
    dup = duplicate(issue, issues)
    if issue["author"]["login"] not in CREW:
        text.append("NOT A CREW MEMBER: close as unsafe.")
    elif dup:
        text.append(f"DUPLICATE of #{dup}: close as skipped.")
    elif re.search(r"['\"`\\$\s]", url):
        text.append("MALFORMED LINK: close as unsafe.")
    elif plat in ("image", "audio", "video") or field(body, "file"):
        fetch_file(d, issue, tools, read, missing, text)
    elif plat == "text" or not url:
        read.append("the note itself")
    elif plat == "github":
        fetch_repo(d, url, tools, read, missing, text)
    elif plat == "x":
        fetch_x(d, url, tools, read, missing, text)
    elif plat in YTDLP_SITES and "/post/" not in url:
        fetch_video(d, url, tools, read, missing, text)
    else:
        fetch_page(d, url, tools, read, missing, text)
        if plat == "threads":
            missing.append("video, if it has one (Threads hides it logged out)")
    save(d, {"n": issue["number"], "platform": plat, "read": read, "missing": missing}, "\n\n".join([f"shared text:\n{body}", *text]))


def save(d, meta, text):
    head = f"#{meta['n']} · {meta['platform']}\nread: {', '.join(meta['read']) or 'nothing'}\nmissing: {', '.join(meta['missing']) or 'nothing'}\n\n"
    open(f"{d}/bundle.txt", "w").write(head + text.strip() + "\n")
    json.dump(meta, open(f"{d}/meta.json", "w"))  # last: its presence marks the issue as fetched


def whisper_batch(whisper, jobs):
    """One process per batch, so the model loads once."""
    out = os.path.dirname(jobs[0][0]) + "/speech"
    run(whisper, "--model", "small", "--compute_type", "int8", "--threads", "5", "--output_format", "txt", "--output_dir", out, *[f for _, f in jobs], timeout=3000)  # fmt: skip
    for d, media in jobs:
        txt = f"{out}/{os.path.splitext(os.path.basename(media))[0]}.txt"
        if os.path.exists(txt):
            meta, text = json.load(open(f"{d}/meta.json")), open(f"{d}/bundle.txt").read().split("\n\n", 1)[1]
            speech = open(txt).read().replace("\n", " ").strip()
            meta["missing"].remove("speech")
            meta["read"].append("full speech" if re.search(r"[^\W\d_]{2}", speech) else "speech (none heard)")
            save(d, meta, f"{text.rstrip()}\n\ntranscript:\n{speech}")


def fetch(out, only):
    os.makedirs(out, exist_ok=True)
    fields = "number,state,title,body,author,labels,createdAt,comments"
    issues = json.loads(gh("issue", "list", "-R", REPO, "--state", "all", "--limit", "5000", "--json", fields))
    json.dump(issues, open(f"{out}/issues.json", "w"))
    if only[:1] == ["--again"]:
        todo = [i for i in issues if f"#{i['number']}" in only]
    else:
        todo = queue(issues, only)
    fresh = [i for i in todo if not os.path.exists(f"{out}/{i['number']}/meta.json")]
    if fresh:
        tools = {name: tool(name) for name in ("yt-dlp", "tesseract")}
        with cf.ThreadPoolExecutor(4) as pool:
            jobs = [(i, pool.submit(fetch_one, i, issues, f"{out}/{i['number']}", tools)) for i in fresh]
        for i, job in jobs:
            if job.exception():
                failed = {"n": i["number"], "platform": platform(i), "read": [], "missing": [f"everything ({job.exception()})"]}
                save(f"{out}/{i['number']}", failed, i["body"])
    metas = [json.load(open(f"{out}/{i['number']}/meta.json")) for i in todo]
    dirs = [f"{out}/{m['n']}" for m in metas if "speech" in m["missing"]]
    media = [(d, f[0]) for d in dirs if (f := files(d, VIDEO_EXT + AUDIO_EXT))]
    if media:
        whisper = tool("whisper-ctranslate2")
        with cf.ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda batch: whisper_batch(whisper, batch), filter(None, (media[::2], media[1::2]))))
    for i in todo:
        d = f"{out}/{i['number']}"
        m = json.load(open(f"{d}/meta.json"))
        sheets = len(glob.glob(f"{d}/sheet*.jpg"))
        print(f"#{m['n']} {m['platform']} · {os.path.getsize(d + '/bundle.txt')} bytes, {sheets} sheets · missing: {', '.join(m['missing']) or 'nothing'} · {i['title'][:60]}")  # fmt: skip
    print(f"{len(todo)} issues in {out}")


# --- posting -----------------------------------------------------------------


def comment(v, meta):
    """The verdict comment; raises ValueError when the verdict may not be posted."""
    axes = ("fit", "new", "actionable", "trustworthy")
    if any(v[k] not in (0, 1, 2, 3) for k in axes):
        raise ValueError("scores are 0 to 3")
    total, verdict, gaps = sum(v[k] for k in axes), v["verdict"], v.get("gaps", "")
    if verdict not in ("worth it", "skipped", "unsafe"):
        raise ValueError(f"unknown verdict {verdict!r}")
    if verdict != "unsafe" and (verdict == "worth it") != (total >= WORTH):
        raise ValueError(f"{verdict} does not match {total}/12")
    if verdict == "worth it" and not v.get("next"):
        raise ValueError("worth it needs a next step")
    if verdict == "skipped" and meta["missing"] and not gaps:
        raise ValueError(f"skipped with unread parts ({', '.join(meta['missing'])}): read them, or say in `gaps` what you tried")
    for note in re.findall(r"Ideas/[\w-]+\.md", json.dumps(v)):
        if not os.path.exists(f"{VAULT}/{note}"):
            raise ValueError(f"no such note: {note}")
    lines = [
        f"**Verdict: {verdict}** — " + " · ".join(f"{k} {v[k]}" for k in axes) + f" = {total}/12",
        f"Safety: {v.get('safety', 'clean')}",
        f"Already known: {v.get('known', 'new')}",
        f"Summary: {v['summary']}",
    ]
    if verdict == "worth it":
        lines.append(f"Next step: {v['next']}")
    read = ", ".join(meta["read"] + v.get("also_read", [])) or "nothing"
    not_read = gaps or ", ".join(meta["missing"])
    lines.append(f"fetch: {meta['platform']}, read: {read}" + (f"; not read: {not_read}" if not_read else ""))
    return "\n".join(lines) + "\n"


def post(out):
    ready, bad = [], []
    for n, v in json.load(open(f"{out}/verdicts.json")).items():
        try:
            meta = json.load(open(f"{out}/{int(n)}/meta.json"))
            open(f"{out}/{int(n)}/comment.md", "w").write(comment(v, meta))
            ready.append((n, v["verdict"], meta["platform"]))
        except (ValueError, KeyError, OSError) as e:
            bad.append(f"#{n}: {e!r}")
    if bad:
        sys.exit("nothing posted\n" + "\n".join(bad))
    for p in {p for _, _, p in ready}:
        gh("label", "create", f"src:{p}", "-R", REPO, "--force")

    def one(job):
        n, verdict, plat = job
        d = f"{out}/{n}"
        if os.path.exists(f"{d}/posted"):
            return
        if not os.path.exists(f"{d}/commented"):
            gh("issue", "comment", n, "-R", REPO, "--body-file", f"{d}/comment.md")
            open(f"{d}/commented", "w").close()
        label = "todo" if verdict == "worth it" else verdict
        gh("issue", "edit", n, "-R", REPO, "--add-label", f"{label},src:{plat}", "--remove-label", "inbox,retry,needs-you")
        if verdict != "worth it":
            gh("issue", "close", n, "-R", REPO)
        open(f"{d}/posted", "w").close()

    with cf.ThreadPoolExecutor(3) as pool:  # GitHub allows about 80 comments a minute
        jobs = [(j[0], pool.submit(one, j)) for j in ready]
    failed = [f"#{n}: {f.exception()}" for n, f in jobs if f.exception()]
    print(f"{len(ready) - len(failed)} of {len(ready)} posted")
    if failed:
        sys.exit("run post again to retry\n" + "\n".join(failed))


# --- self-test ---------------------------------------------------------------


def self_test():
    def issue(n, body, labels=("inbox",)):
        return {"number": n, "state": "OPEN", "body": body, "labels": [{"name": l} for l in labels], "createdAt": f"{n:04}"}

    a = issue(1, "x\n\nkind: youtube-short\nurl: https://youtube.com/shorts/a?is=1\nid: p\nvia: android")
    b = issue(2, "https://youtube.com/shorts/a?si=2\n\nvia: laptop", ())
    c = issue(3, "written by hand", ())
    d = issue(4, "see https://x.com/a/status/9?s=20，好\nid: q")
    every = [a, b, c, d]
    assert [i["number"] for i in queue(every)] == [1, 2, 4]
    assert [i["number"] for i in queue(every, ["#2"])] == [2]
    assert [i["number"] for i in queue(every, ["youtube"])] == [1, 2]
    assert link(d["body"]) == "https://x.com/a/status/9?s=20" and platform(d) == "x" and platform(c) == "text"
    assert (duplicate(b, every), duplicate(a, every), duplicate(d, every)) == (1, None, None)
    ig = "https://www.instagram.com/p/A/?"
    assert normal(ig + "abcd=1") == normal(ig + "wxyz=2") != normal("https://instagram.com/p/B")
    assert vtt_text("WEBVTT\n\n00:01 --> 00:02\n<c>Hi &amp; bye</c>\nHi & bye\nnext") == "Hi & bye next"
    assert names("Get github.com/w/skills now\nmicrosoft / markitdown\nand/or 3.5 v1.0") == ["github.com/w/skills", "microsoft / markitdown"]
    assert public("https://a.com/x") and not any(map(public, ("http://a.com", "https://localhost/", "https://10.0.0.1/", "https://[::1]/")))
    v = {"verdict": "skipped", "fit": 1, "new": 1, "actionable": 1, "trustworthy": 1, "summary": "s"}
    full, part = {"platform": "web", "read": ["page text"], "missing": []}, {"platform": "web", "read": [], "missing": ["frames"]}
    assert "= 4/12" in comment(v, full)
    assert "not read: frames, blocked" in comment({**v, "gaps": "frames, blocked"}, part)
    for bad, meta in (
        (v, part),
        ({**v, "fit": 3, "new": 3}, full),
        ({**v, "verdict": "worth it", "fit": 3, "new": 3}, full),
        ({**v, "fit": 4}, full),
        ({**v, "known": "Ideas/no-such-note-x.md"}, full),
    ):
        try:
            comment(bad, meta)
        except ValueError:
            continue
        raise AssertionError(bad)
    x_self_test()
    print("self-test ok")


def x_self_test():
    """fetch_x with the network faked: a cut post is read in full from Thread Reader, or listed as missing."""
    global run
    real, head = run, "Markdown Content:\n24 views\n\nThe setup is vanilla. There is no one correct way to"
    cut = "The setup is vanilla.<br><br>There is no one correct way to…"
    full, login = head + " use it.", "Markdown Content:\nLogin with X to see your unrolled threads"
    for post, page, ok in (
        (cut, full, True),
        (cut + ' <a href="https://t.co/a">pic.twitter.com/a</a>', full, True),
        (cut, login, False),
        (cut, head + "…", False),
        (cut, "", False),
        ("A short post", None, True),
    ):
        asked = []

        def fake(*cmd, **_):
            if "https://publish.x.com/oembed" in cmd:
                return 0, json.dumps({"html": f"<blockquote><p>{post}</p>&mdash; a</blockquote>"}), ""
            if cmd[-1] == "https://r.jina.ai/https://threadreaderapp.com/thread/9.html":
                asked.append(cmd)
                return 0, page, ""
            return 1, "", ""

        run, read, missing, text = fake, [], [], []
        try:
            with tempfile.TemporaryDirectory() as d:
                fetch_x(d, "https://x.com/a/status/9?s=20", {"yt-dlp": "yt-dlp"}, read, missing, text)
        finally:
            run = real
        assert bool(asked) == (page is not None), post
        assert ("post text" in read) == ok, (post, page, read)
        assert any(m.startswith("post text") for m in missing) != ok, (post, page, missing)
        assert ("way to use it." in "".join(text)) == (page == full), (post, page, text)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["fetch", out, *only]:
            fetch(os.path.abspath(out), only)
        case ["post", out]:
            post(os.path.abspath(out))
        case ["--self-test"]:
            self_test()
        case _:
            sys.exit(__doc__)
