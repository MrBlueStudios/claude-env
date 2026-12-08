#!/usr/bin/env bash
# nix-lane <command...>: one Nix job at a time, started only with enough memory free, one build
# with two cores. Parallel Nix builds beside Claude sessions took this 30 GB laptop down twice;
# nix-daemon builds run outside any user memory cap, so the lane is the only limit they have.
#   NIX_LANE_MIN_MB   MemAvailable needed to start (default 9000); waits up to 1 h, then exits 75
set -uo pipefail
[ $# -gt 0 ] || { echo "usage: nix-lane <command...>" >&2; exit 64; }
min="${NIX_LANE_MIN_MB:-9000}"
exec 9>"${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/nix-lane.lock"
flock 9
for _ in $(seq 180); do
  a=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
  [ "$a" -ge "$min" ] && break
  sleep 20
done
[ "$a" -ge "$min" ] || { echo "nix-lane: only $a MB available after 1 h, not started" >&2; exit 75; }
export NIX_CONFIG=$'max-jobs = 1\ncores = 2'
"$@" 9>&-
