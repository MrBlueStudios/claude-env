# Native cmode panes

Rust ports of the `cmode` Textual panes (`modules/home/scripts/cmode.py`). Same inputs, same
screen, one static binary of ~0.5 MB instead of a Python interpreter plus Textual.

**Language: Rust** (MIT/Apache-2.0 toolchain). Dependencies: `crossterm` (MIT), `serde_json`
(MIT OR Apache-2.0); all 47 crates in the tree are MIT/Apache/Unlicense/Unicode-3.0
(`cargo metadata | jq .packages[].license`). No GPL, so shipping to customers is fine.
Why not C/Zig: no gain over Rust at this size, and no memory-safety net on file parsing.

## Which dashboards move

| pane | status | why |
|---|---|---|
| tasks | **done** (`cmode-tasks`) | pure file reads, polled every 1.5 s |
| sites | next | HTTP/TLS checks, std + one TLS crate |
| artifacts | next | file reads |
| roblox | next | file reads |
| council | later | reads council state files |
| status | later | usage/cost math, `limits.json`, git state |
| todo | last | writes the vault checkboxes (Léon's data) and launches sessions |
| brain | last | markdown tree, vault graph, selection file |

Todo and brain go last because they own the contracts other things depend on (see the
`cmode-dashboard-contracts` memory). The pane list is `APPS` in `cmode.py`.

## Measured: tasks pane (2026-12-21)

Fixture session of 4 tasks, 200x50 pty, 5 s warm-up then 30 s window, two runs each
(`measure.py` harness: RSS from `/proc/<pid>/status`, CPU from utime+stime ticks).

| | RSS | idle CPU |
|---|---|---|
| Python `cmode tasks` | 52.4 / 52.5 MiB | 0.30 / 0.27 % |
| Rust `cmode-tasks` | 2.4 / 2.4 MiB | 0.00 / 0.00 % |

About 22x less memory, CPU below the tick resolution (0.01 %). The Kitty window around each
pane is not counted on either side.

## Parity (tasks)

Ported: list, progress bar, attention banner, notify-send, the shared `cmode-notified-<sid>`
file (both versions can run side by side), the kitty tab title and `focus-tab`, and the Enter
detail card (j/k select, Enter opens, Esc/q/Enter closes). The kitty calls only run inside kitty
and are not covered by a test; the rest is. Still open: packaging in Nix (buildRustPackage) and
pointing `claude-mode` at `cmode-tasks`.

## Build and test

`just test-native` (needs a C linker; on NixOS it runs through `nix shell nixpkgs#gcc`).
