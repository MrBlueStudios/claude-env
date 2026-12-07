#!/usr/bin/env python3
"""Look up a project's licence on its registry and say whether we may build on it commercially.

    licence-check github:owner/repo      # or a github.com URL
    licence-check hf:owner/model         # or a huggingface.co URL (models)
    licence-check pypi:name              # or a pypi.org/project URL
    licence-check npm:@scope/name        # or an npmjs.com/package URL
    licence-check --self-test            # offline asserts, network faked

Prints the licence as the registry states it, then a verdict line. Exit 0 ok, 1 flag (copyleft:
read the terms before shipping or hosting it), 2 out (non-commercial), 3 unknown (read the terms
yourself), 64 bad target. The policy is CLAUDE.md's: permissive licences are ok, GPL and kin are
flagged, non-commercial is out. Only an explicit signal gives ok or out; anything else, a custom
model licence, a missing licence, an unreachable API, is unknown. Stdlib only, no key.
"""

import http.client
import json
import re
import sys
import urllib.error
import urllib.request

OK = {  # SPDX ids; keyed by lowercase because Hugging Face writes them that way
    s.lower(): s
    for s in "MIT Apache-2.0 BSD-2-Clause BSD-3-Clause ISC 0BSD Unlicense CC0-1.0 Zlib BSL-1.0 CC-BY-4.0 AFL-3.0 Python-2.0 BlueOak-1.0.0".split()
}
# Free-text names the registries use where an SPDX id was expected.
ALIASES = {
    "mit license": "MIT",
    "isc license": "ISC",
    "apache software license": "Apache-2.0",  # classifier covers 1.1 and 2.0, both permissive
    "bsd license": "BSD-3-Clause",  # every BSD variant allows commercial use
}
FLAG_RE = re.compile(
    r"\b(a|l)?gpl|^(mpl|epl|cddl|eupl|osl|cpl)-|^ms-rl$|^cc-by-sa-|^gnu |general public license"
    r"|^(mozilla|eclipse) public|^common development"
)
OUT_RE = re.compile(r"(^|[-_ ])nc([-_ ]|$)|non-?commercial")
CODES = {"ok": 0, "flag": 1, "out": 2, "unknown": 3}
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
TARGETS = [
    (
        r"(?:github:|https://github\.com/)(%s/%s?)(?:\.git)?(?:/.*)?" % (NAME, NAME),
        "github",
    ),
    (r"(?:hf:|https://huggingface\.co/)(%s/%s)(?:/.*)?" % (NAME, NAME), "hf"),
    (r"(?:pypi:|https://pypi\.org/project/)(%s)/?" % NAME, "pypi"),
    (r"(?:npm:|https://www\.npmjs\.com/package/)((?:@%s/)?%s)/?" % (NAME, NAME), "npm"),
]


def parse_target(raw):
    """'github:o/r' or a registry URL -> (registry, name), or None when it is neither."""
    for pattern, registry in TARGETS:
        m = re.fullmatch(pattern, raw.strip())
        if m:
            return registry, m.group(1)
    return None


def _word(token):
    t = ALIASES.get(token.lower(), token)
    low = t.lower()
    if OUT_RE.search(low):
        return "out"
    if FLAG_RE.search(low):
        return "flag"
    return "ok" if low in OK else "unknown"


def classify(expr):
    """SPDX expression or registry free text -> 'ok' | 'flag' | 'out' | 'unknown'.

    OR is the licensee's choice (an ok alternative makes it ok; failing that an unknown one keeps
    it unknown), AND binds all of them (worst one). Operators are uppercase, as SPDX writes them,
    so "v2 or later" in a free-text name stays one name. WITH exceptions are ignored: GPL plus an exception is still GPL.
    """
    expr = (expr or "").strip()
    if not re.search(
        r"\s(AND|OR|WITH)\s", expr
    ):  # one name, maybe free text with spaces
        return _word(expr) if expr else "unknown"
    parts = re.split(r"(\(|\)|\s+(?:AND|OR|WITH)\s+)", expr)
    toks = [t for t in (p.strip() for p in parts) if t]
    pos = 0

    def peek():
        return toks[pos].upper() if pos < len(toks) else None

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def factor():
        if peek() == "(":
            take()
            v = alt()
            if peek() == ")":
                take()
            return v
        if peek() in (None, ")", "AND", "OR", "WITH"):
            return "unknown"
        v = _word(take())
        if peek() == "WITH":
            take()
            if pos < len(toks):
                take()
        return v

    def conj():
        vs = [factor()]
        while peek() == "AND":
            take()
            vs.append(factor())
        for w in ("out", "unknown", "flag"):
            if w in vs:
                return w
        return "ok"

    def alt():
        vs = [conj()]
        while peek() == "OR":
            take()
            vs.append(conj())
        for w in ("ok", "unknown", "flag"):
            if w in vs:
                return w
        return "out"

    if not toks:
        return "unknown"
    v = alt()
    return (
        v if pos == len(toks) else "unknown"
    )  # leftovers: not an expression we understand


def fetch_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "licence-check", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def licence_of(registry, name, fetch):
    """-> (licence string as stated, or None when the registry states none)."""
    if registry == "github":
        lic = fetch(f"https://api.github.com/repos/{name}").get("license") or {}
        spdx = lic.get("spdx_id")
        return (
            spdx or None
        )  # NOASSERTION stays: a licence file exists that GitHub cannot name
    if registry == "hf":
        d = fetch(f"https://huggingface.co/api/models/{name}")
        lic = (d.get("cardData") or {}).get("license")
        if isinstance(lic, list):
            lic = " AND ".join(lic)
        if not lic:
            lic = next(
                (t[8:] for t in d.get("tags", []) if t.startswith("license:")), None
            )
        if lic == "other":  # the real terms are in license_name / license_link
            lic = (d.get("cardData") or {}).get("license_name") or "other"
        return OK.get((lic or "").lower(), lic)
    if registry == "pypi":
        info = fetch(f"https://pypi.org/pypi/{name}/json").get("info", {})
        if info.get("license_expression"):
            return info["license_expression"]
        text = (info.get("license") or "").strip()
        if (
            text
            and "\n" not in text
            and len(text) <= 60
            and classify(text) != "unknown"
        ):
            return text
        cls = [
            c.split(" :: ")[-1]
            for c in info.get("classifiers", [])
            if c.startswith("License ::")
        ]
        # "... v3 (GPLv3)": the parenthesis would read as grouping once the names are joined
        cls = [re.sub(r"\s*\([^)]*\)$", "", c) for c in cls if c != "OSI Approved"]
        return (
            " AND ".join(cls) or text or None
        )  # a placeholder text still beats "no licence"
    d = fetch(f"https://registry.npmjs.org/{name.replace('/', '%2f')}/latest")
    lic = d.get("license")
    if isinstance(lic, dict):
        lic = lic.get("type")
    if not lic and d.get("licenses"):
        lic = " OR ".join(
            x.get("type", "") if isinstance(x, dict) else str(x) for x in d["licenses"]
        )
    return lic or None


REASONS = {
    "ok": "permissive, fine for commercial use",
    "flag": "copyleft: read the terms before shipping or hosting it for customers",
    "out": "non-commercial: we cannot build on it",
    "unknown": "cannot decide: read the terms",
}


def check(raw, fetch=fetch_json):
    """-> (exit code, text)."""
    t = parse_target(raw)
    if t is None:
        return (
            64,
            f"{raw!r} is not a target: use github:o/r, hf:o/m, pypi:name or npm:name",
        )
    try:
        lic = licence_of(*t, fetch)
    except urllib.error.HTTPError as e:
        why = {404: "not found", 403: "rate limited", 429: "rate limited"}.get(
            e.code, f"HTTP {e.code}"
        )
        return 3, f"unknown: {t[0]} answered {why} for {t[1]}; read the terms"
    except (OSError, http.client.HTTPException, ValueError, AttributeError, TypeError) as e:
        return 3, f"unknown: could not read {t[0]} ({e}); read the terms"
    if lic is not None and not isinstance(lic, str):  # a shape we do not know must not crash into exit 1 (flag)
        return 3, f"unknown: {t[0]} states the licence as {lic!r}; read the terms"
    if lic is None:
        return (
            3,
            "no licence stated\nunknown: no licence means all rights reserved; read the terms",
        )
    v = classify(lic)
    return CODES[v], f"{lic}\n{v}: {REASONS[v]}"


def self_test():
    for raw, want in {
        "github:o/r": ("github", "o/r"),
        "https://github.com/o/r.git": ("github", "o/r"),
        "https://github.com/o/r/tree/main": ("github", "o/r"),
        "hf:black-forest-labs/FLUX.1-dev": ("hf", "black-forest-labs/FLUX.1-dev"),
        "https://huggingface.co/o/m": ("hf", "o/m"),
        "pypi:requests": ("pypi", "requests"),
        "https://pypi.org/project/requests/": ("pypi", "requests"),
        "npm:@sveltejs/kit": ("npm", "@sveltejs/kit"),
        "https://www.npmjs.com/package/left-pad": ("npm", "left-pad"),
    }.items():
        assert parse_target(raw) == want, raw
    for raw in [
        "github:onlyone",
        "github:a/b;rm -rf",
        "pypi:a b",
        "npm:@x",
        "ftp://x",
        "",
    ]:
        assert parse_target(raw) is None, raw

    for expr, want in {
        "MIT": "ok", "Apache-2.0": "ok", "BSD-3-Clause": "ok", "ISC": "ok", "mit": "ok",
        "MIT License": "ok", "(MIT OR Apache-2.0)": "ok", "MIT OR GPL-3.0-only": "ok",
        "MIT AND GPL-3.0-only": "flag", "GPL-3.0-only": "flag", "AGPL-3.0-or-later": "flag",
        "LGPL-2.1": "flag", "MPL-2.0": "flag", "CC-BY-SA-4.0": "flag",
        "GPL-2.0-only WITH Classpath-exception-2.0": "flag", "GNU General Public License v3 (GPLv3)": "flag",
        "LGPL with exceptions": "flag", "GPLv3": "flag", "GPL": "flag", "WTFPL": "unknown",
        "GNU General Public License v2 or later": "flag", "GNU Lesser General Public License v3 or later": "flag",
        "Mozilla Public License 2.0": "flag", "Eclipse Public License 2.0": "flag",
        "Apache Software License": "ok", "BSD License": "ok", "UNKNOWN": "unknown",
        "CC-BY-NC-4.0": "out", "CC-BY-NC-SA-4.0": "out", "PolyForm-Noncommercial-1.0.0": "out",
        "flux-1-dev-non-commercial-license": "out", "MIT AND CC-BY-NC-4.0": "out",
        "GPL-3.0-only OR CC-BY-NC-4.0": "flag", "MIT OR custom-terms": "ok",
        "GPL-3.0-only OR custom-terms": "unknown",
        "BUSL-1.1": "unknown", "llama3": "unknown", "other": "unknown", "NOASSERTION": "unknown",
        "SEE LICENSE IN LICENSE": "unknown", "": "unknown",
        "(": "unknown", "MIT AND": "unknown", "OR": "unknown", "MIT MIT": "unknown",
    }.items():  # fmt: skip
        assert classify(expr) == want, (expr, classify(expr), want)

    def api(**routes):
        def fetch(url):
            for part, body in routes.items():
                if part in url:
                    if isinstance(body, Exception):
                        raise body
                    return body
            raise AssertionError(f"unexpected url {url}")

        return fetch

    gone = urllib.error.HTTPError("u", 404, "nf", {}, None)
    cases = [
        ("github:o/r", {"repos/o/r": {"license": {"spdx_id": "MIT"}}}, 0, "MIT\nok"),
        ("github:o/r", {"repos/o/r": {"license": {"spdx_id": "AGPL-3.0"}}}, 1, "AGPL-3.0\nflag"),
        ("github:o/r", {"repos/o/r": {"license": None}}, 3, "no licence stated"),
        ("github:o/r", {"repos/o/r": {"license": {"spdx_id": "NOASSERTION"}}}, 3, "NOASSERTION\nunknown"),
        ("github:o/r", {"repos/o/r": gone}, 3, "not found"),
        ("github:o/r", {"repos/o/r": urllib.error.HTTPError("u", 403, "rl", {}, None)}, 3, "rate limited"),
        ("github:o/r", {"repos/o/r": ConnectionResetError("reset")}, 3, "could not read github"),
        ("pypi:p", {"pypi/p/json": {"info": {"license": "UNKNOWN", "classifiers": ["License :: OSI Approved :: MIT License"]}}}, 0, "MIT License\nok"),
        ("pypi:p", {"pypi/p/json": {"info": {"license": "Proprietary", "classifiers": []}}}, 3, "Proprietary\nunknown"),
        ("github:o/r", {"repos/o/r": urllib.error.URLError("down")}, 3, "could not read github"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": "apache-2.0"}}}, 0, "Apache-2.0\nok"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": "cc-by-nc-4.0"}}}, 2, "out"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": "other", "license_name": "flux-1-dev-non-commercial-license"}}}, 2, "out"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": "other"}}}, 3, "unknown"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": "llama3"}}}, 3, "llama3\nunknown"),
        ("hf:o/m", {"models/o/m": {"tags": ["license:mit"]}}, 0, "MIT\nok"),
        ("hf:o/m", {"models/o/m": {"cardData": {}, "tags": []}}, 3, "no licence stated"),
        ("pypi:p", {"pypi/p/json": {"info": {"license_expression": "MIT OR Apache-2.0"}}}, 0, "MIT OR Apache-2.0\nok"),
        ("pypi:p", {"pypi/p/json": {"info": {"license": "MIT"}}}, 0, "MIT\nok"),
        ("pypi:p", {"pypi/p/json": {"info": {"license": "Copyright (c) x\n\nPermission is hereby granted", "classifiers": ["License :: OSI Approved :: MIT License"]}}}, 0, "MIT License\nok"),
        ("pypi:p", {"pypi/p/json": {"info": {"classifiers": ["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"]}}}, 1, "flag"),
        ("pypi:p", {"pypi/p/json": {"info": {"classifiers": ["License :: OSI Approved :: MIT License", "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"]}}}, 1, "flag"),
        ("pypi:p", {"pypi/p/json": {"info": {"license": "", "classifiers": []}}}, 3, "no licence stated"),
        ("npm:@s/n", {"%40s%2fn/latest".replace("%40", "@"): {"license": "MIT"}}, 0, "MIT\nok"),
        ("npm:n", {"n/latest": {"license": {"type": "ISC"}}}, 0, "ISC\nok"),
        ("npm:n", {"n/latest": {"licenses": [{"type": "MIT"}, {"type": "Apache-2.0"}]}}, 0, "MIT OR Apache-2.0"),
        ("npm:n", {"n/latest": {"license": "SEE LICENSE IN LICENSE.md"}}, 3, "unknown"),
        ("npm:n", {"n/latest": {}}, 3, "no licence stated"),
        ("npm:n", {"n/latest": gone}, 3, "not found"),
        ("npm:n", {"n/latest": ["not", "an", "object"]}, 3, "could not read"),
        ("npm:n", {"n/latest": {"license": ["MIT"]}}, 3, "unknown"),
        ("npm:n", {"n/latest": {"license": 7}}, 3, "unknown"),
        ("hf:o/m", {"models/o/m": {"cardData": {"license": [1]}}}, 3, "unknown"),
        ("pypi:p", {"pypi/p/json": {"info": {"license_expression": ["MIT"]}}}, 3, "unknown"),
    ]  # fmt: skip
    for raw, routes, code, text in cases:
        got = check(raw, api(**routes))
        assert got[0] == code and text in got[1], (raw, routes, got)
    assert check("github:a/b;rm", api())[0] == 64
    print("self-test ok")


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        return 0
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 64
    code, text = check(argv[0])
    print(text, file=sys.stderr if code == 64 else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
