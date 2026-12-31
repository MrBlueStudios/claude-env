# claude-guard: PreToolUse policy for Claude Code's Bash tool.
#
# Installed through /etc/claude-code/managed-settings.json (modules/system/guard.nix),
# so no session or project setting can switch it off. Reads the hook payload on stdin.
#   - no output, exit 0  -> no opinion; the normal permission flow continues
#   - JSON "deny"        -> the command never runs
#   - JSON "ask"         -> you are asked, even in auto-accept modes
# Tested by modules/system/claude-code/guard-test.sh (`just test-guard`).

input="$(cat)"
cmd="$(jq -r 'if .tool_name == "Bash" then .tool_input.command // "" else "" end' <<<"$input")"

# The early exit: every rule below needs one of these words, so a command with none of them skips
# the ~20 processes the rules start. Plain text between the |, no wildcards. A new rule adds its
# word here; guard-test.sh proves that each rule has one. Quotes and backslashes are deleted first,
# as `c"url"` is curl. No ${cmd//…} for that: quadratic, 3.5 s on 560 kB of quotes.
risky='rm|curl|wget|push|nh|nixos-rebuild|\.env|/run/agenix/|/\.ssh/id_|rtk|project-brain/Keep|project-brain/\.obsidian|777|mkfs|of=/dev/|:\(\)'
unquoted="$(tr -d "'\"\\\\" <<<"$cmd")"
[[ "$unquoted" =~ $risky ]] || exit 0

cwd="$(jq -r '.cwd // ""' <<<"$input")"
home="${HOME:-/nonexistent}"

decide() {
  jq -cn --arg d "$1" --arg r "claude-guard: $2" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: $d, permissionDecisionReason: $r}}'
  exit 0
}
deny() { decide deny "$1"; }
ask() { decide ask "$1"; }
has() { grep -qP -- "$1" <<<"$cmd"; }

# ── Always denied ───────────────────────────────────────────────────────────
has ':\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:' && deny "fork bomb"
has '(^|[\s;&|(])mkfs(\.\w+)?(\s|$)' && deny "filesystem format (mkfs)"
has '\bdd\b[^;&|]*\bof=/dev/' && deny "raw write to a block device (dd of=/dev/...)"
# ── A download piped into an interpreter ───────────────────────────────────
# Read as shell words, not raw text: a regex cannot see quotes, so `'bash'`, `FOO="a b" bash`,
# `-H "a&b"` and `|&` slipped past it, and `| python3 parse.py` was a false alarm.
# jq lexes the command once, left to right (possessive patterns, no backtracking), unquotes each
# word, and lexes every word that holds a space or an operator again (`bash -c "curl … | sh"`,
# `"$(curl … | sh)"`). It prints [PYTHONINSPECT seen with a download pipe, the stages that read a download from a pipe
# and name something check_stage acts on]. jq's scan is quadratic in the token count (it counts
# characters from the start for every match), so it runs only when curl/wget appears, under a
# timeout that denies: the hook's own 10 s timeout would let the command through.
# shortcut: a lexer, not bash's parser: `$'\x63url'`, `$VAR`, `eval` and quoting crafted to parse
# differently still pass; this guards against mistakes, not an adversary; upgrade if one shows up.
# shellcheck disable=SC2016  # jq source
lexer='
def unquote: gsub("\\$\u0027(?<a>(?:[^\u0027\\\\]|\\\\[\\s\\S])*+)\u0027|\u0027(?<s>[^\u0027]*+)\u0027|\"(?<d>(?:[^\"\\\\]|\\\\[\\s\\S])*+)\"|\\\\(?<e>[\\s\\S])";
  if .a then .a elif .s then .s
  elif .d then .d | gsub("\\\\(?<c>[\"\\\\$`])"; .c) | gsub("\\\\\n"; "")
  elif .e == "\n" then "" else .e end);
def lex1: [scan("\\\\\n|(?<![^\\s|&;()<>\u0001])#[^\n]*+|[0-9]*+(?:<<<|<<-?|<>|<&|>&|>>|>\\||&>>?|<|>)(?:[0-9]++-?|-)?|\\|\\||\\|&|\\||&&|&|;;|;|\\$\\(|[()`\n\u0001]|(?:[^\\s|&;()<>\u0027\"\\\\`$\u0001]++|\\$(?![(\u0027])|\\$\u0027(?:[^\u0027\\\\]|\\\\[\\s\\S])*+\u0027|\\\\[\\s\\S]|\u0027[^\u0027]*+\u0027|\"(?:[^\"\\\\]|\\\\[\\s\\S])*+\")++")
  | if . == "\\\n" or startswith("#") then empty
    elif test("^[0-9]*[<>]|^&>") then "r" + .
    elif test("^(?:[|&;()`\n\u0001]|\\$\\()") then "o" + .
    else "w" + unquote end];
# A word is not lexed again when its stage starts with a tool that never runs its arguments
# (`jq "test(\"curl|bash\")"` and `git commit -m "curl | sh"` were denied), unless it holds a $(…)
# or `…`, which bash runs before any tool sees the word.
# git and jj only for subcommands that take text: `rebase --exec`, `submodule foreach`, `-c alias.x=!…`
# and `jj util exec` run theirs.
def inert: (.[0] | test("^w(?:\\S*/)?(?:jq|grep|egrep|fgrep|rg|echo|printf)$"))
  or ((.[0] | test("^w(?:\\S*/)?(?:git|jj)$")) and (.[1] // "" | test("^w(?:commit|describe|desc|log|tag)$")));
def lex: lex1 as $t | [$t | to_entries[] | select(.value | startswith("o")) | .key] as $ops
  | $t + [range($t | length) as $i | $t[$i] | select(startswith("w") and (.[1:] | test("[\\s|&;()<>`]|\\$\\(")))
    | select((.[1:] | test("`|\\$\\(")) or (($ops | bsearch($i) | -1 - . | if . > 0 then $ops[. - 1] else -1 end) as $o | $t[$o + 1:$o + 3] | inert | not))
    | ["o\u0001"] + (.[1:] | lex)] | flatten;
# State: cur = the words of this stage, cdl = they hold a download, dl = stdin carries one,
# base = what dl falls back to after ; && || (the stdin of a group), has = a download seen in this
# group, pend = a closed group held one, st = the open frames.
def init: {cur: [], cdl: false, dl: false, base: false, has: false, pend: false, cont: false, skip: false, bt: false, st: [], out: []};
def flush: (if .dl and (.cur | length) > 0 then .out += [.cur] else . end) | (if .cdl then .has = true else . end);
# A frame: "s" (a $(…), `…` or >(…) inside a word: the stage goes on after it), "g" (a group)
# or "c" (case … esac, whose pattern parentheses open and close nothing).
def push($kind; $in): .st += [{kind: $kind, cur, cdl, dl, base, has, bt}]
  | .base = $in | .dl = $in | .has = false | .cur = [] | .cdl = false | .pend = false | .cont = false;
def pop: .has as $g | (.st[-1] // (init | .kind = "g")) as $f | .st = .st[:-1] | .base = $f.base | .bt = $f.bt
  | if $f.kind == "s" then .cur = $f.cur | .cdl = ($f.cdl or $g) | .dl = $f.dl | .has = $f.has
    else .cur = [] | .cdl = false | .pend = $g | .dl = false | .has = ($f.has or $g) | .cont = false end;
def sep($o): .dl = .base | .pend = false | .cont = ($o == "&&" or $o == "||") | .cur = [] | .cdl = false;
def op($o): .skip = false
  | if $o == "$(" then push("s"; .dl)
    elif $o == "psub" then push("s"; .dl or .cdl)
    elif $o == "`" and (.bt | not) then push("s"; .dl) | .bt = true
    else flush
    | if $o == "|" or $o == "|&" then .dl = (.dl or .cdl or .pend) | .pend = false | .cont = true | .cur = [] | .cdl = false
      elif ($o == "(" or $o == ")") and (.st[-1] // {}).kind == "c" then sep($o)
      elif $o == ")" and (.st | length) == 0 then sep($o)
      elif $o == "case" then push("c"; .dl)
      elif $o == "(" then push("g"; .dl)
      elif $o == ")" or $o == "`" then pop
      elif $o == "\u0001" then .out as $out | init | .out = $out
      else sep($o) end
    end;
if $mode == "words" then lex1 | map(select(startswith("w")) | .[1:] + "\u0000") | add // "" else
lex
| (any(.[]; startswith("wPYTHONINSPECT="))) as $inspect
| reduce (.[], "o\u0001") as $t (init;
    $t[1:] as $v
    | if $t[:1] == "r" then .skip = ($v | test("(?:<<-|[<>&|])$"))
      elif $t == "o(" and .skip then op("psub")
      elif $t[:1] == "w" and .skip then .skip = false
      elif $t[:1] == "w" and .cur == [] and $v == "{" then op("(")
      elif $t[:1] == "w" and .cur == [] and $v == "}" then op(")")
      elif $t[:1] == "w" and .cur == [] and $v == "case" then op("case")
      elif $t[:1] == "w" and .cur == [] and $v == "esac" and (.st[-1] // {}).kind == "c" then op("esac") | pop
      elif $t[:1] == "w" then .cur += [$v] | .cdl = (.cdl or ($v | test("\\b(?:curl|wget)\\b"))) | .cont = false
      elif $v == "\n" and .cur == [] and .cont then .
      else op($v) end)
# PYTHONINSPECT anywhere with a download piped anywhere is denied, as the old rule did.
| (if $inspect and (.out | length) > 0 then "1" else "0" end) as $insp
| [.out[] | select(any(.[]; test("sh|perl|python|node|deno|bun|ruby|php|sudo|doas|run0|env|nice|exec|time|stdbuf|nohup|setsid|command|nix|\\\\|PYTHONINSPECT")))]
| $insp + "\u0000" + (map(map(. + "\u0000") | add + "\u0001\u0000") | add // "")
end'

# Skip the options of a launcher at w[i]. Short letters in $1 and long names matching $2 take a value.
# Sets `seen` (the short flags), `longs` (the long ones) and `vals` (the values, as flag=value).
opts() {
  local a j c
  seen="" longs="" vals=()
  while [ "$i" -lt "$n" ]; do
    a="${w[$i]}"
    case "$a" in
      --) i=$((i + 1)); return ;;
      -) ;; # `env -`: an empty environment, not the command
      --*=*) longs+=" ${a%%=*}"; vals+=("${a#--}") ;;
      --?*)
        longs+=" $a"
        if [[ "${a#--}" =~ ^($2)$ ]]; then i=$((i + 1)); vals+=("${a#--}=${w[$i]:-}"); fi
        ;;
      -?*)
        for ((j = 1; j < ${#a}; j++)); do
          c="${a:j:1}"; seen+="$c"
          if [[ -n "$1" && "$1" == *"$c"* ]]; then
            if ((j + 1 < ${#a})); then vals+=("$c=${a:j+1}"); else i=$((i + 1)); vals+=("$c=${w[$i]:-}"); fi
            break
          fi
        done
        ;;
      *) return ;;
    esac
    i=$((i + 1))
  done
}

# The words of one pipeline stage that reads a download: deny if they start an interpreter.
check_stage() {
  local -a w=("$@") vals=() extra
  local i=0 n=$# seen longs name v inst k
  while [ "$i" -lt "$n" ]; do
    [ "$SECONDS" -lt 7 ] || deny "too long to check for a download piped into a shell; split the command"
    name="${w[$i]##*/}"
    [[ "$name" == *\\* ]] && printf -v name '%b' "$name" # a $'\x62ash' word
    case "${w[$i]}" in
      PYTHONINSPECT=*) inspect=1; i=$((i + 1)); continue ;;
    esac
    if [[ "${w[$i]}" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then i=$((i + 1)); continue; fi
    i=$((i + 1))
    case "$name" in
      sudo)
        opts CDgprRtTUu 'user|group|chdir|chroot|close-from|prompt|role|type|command-timeout|other-user|host'
        # -s / -i / --shell / --login start a root shell that reads the download from stdin.
        [[ "$seen" == *[si]* || "$longs " =~ \ --(shell|login)\  ]] && deny "piping a download into a shell"
        ;;
      doas) opts uC ''; [[ "$seen" == *s* ]] && deny "piping a download into a shell" ;;
      run0)
        opts ugD 'user|group|nice|chdir|setenv|unit|property|description|slice|machine|background|shell-prompt-prefix|area'
        [ "$i" -ge "$n" ] && deny "piping a download into a shell" # no command: run0 starts a shell
        ;;
      env)
        opts uCS 'unset|chdir|split-string'
        inst=""
        for v in "${vals[@]}"; do
          case "$v" in S=* | split-string=*) inst+=" ${v#*=}" ;; esac
        done
        if [ -n "$inst" ]; then # -S words are env's own arguments: read them again behind env
          v="$(printf '%s' "$inst" | timeout 2 jq -Rsj --arg mode words "$lexer" | tr '\0' '\2')" ||
            deny "too long to check for a download piped into a shell; split the command"
          IFS=$'\2' read -r -d '' -a extra < <(printf '%s' "$v") || true
          w=(env "${extra[@]}" "${w[@]:$i}"); i=0; n=${#w[@]}
        fi
        ;;
      nice) opts n 'adjustment' ;;
      exec) opts a '' ;;
      time) opts fo 'format|output' ;;
      timeout) opts sk 'signal|kill-after'; i=$((i + 1)) ;; # and the duration
      stdbuf) opts ioe 'input|output|error' ;;
      nohup | setsid | command) opts '' '' ;;
      nix)
        # `nix run nixpkgs#python3 [-- args]` runs the attribute's main program.
        for ((k = i; k < n; k++)); do [ "${w[$k]}" = run ] && break; done
        inst=""
        for ((k = k + 1; k < n; k++)); do [[ "${w[$k]}" == *'#'* ]] && inst="${w[$k]}" && break; done
        [ -n "$inst" ] || return 0
        inst="${inst##*#}"; inst="${inst##*.}"
        extra=("${w[@]:k+1}")
        for ((v = k + 1; v < n; v++)); do [ "${w[$v]}" = -- ] && extra=("${w[@]:v+1}") && break; done
        w=("$inst" "${extra[@]}") i=0 n=$((1 + ${#extra[@]}))
        ;;
      *)
        if [[ "$name" =~ ^((ba|z|da|k)?sh|perl)$ ]]; then deny "piping a download into a shell"; fi
        # These read their program from stdin only with no script argument, or with `-`.
        if [[ "$name" =~ ^(node|nodejs|deno|bun|ruby|php)$ ]]; then
          [ "$i" -ge "$n" ] && deny "piping a download into an interpreter"
          for v in "${w[@]:$i}"; do [[ "$v" =~ ^(-|/dev/stdin|/dev/fd/0)$ ]] && deny "piping a download into an interpreter"; done
        fi
        [[ "$name" =~ ^python[0-9.]*t?$ ]] && check_python "${w[@]:$i}"
        return 0
        ;;
    esac
  done
  return 0
}

# python reads its script from stdin unless -c, -m or a script file comes first; -i (or
# PYTHONINSPECT) reads stdin as code even then.
# shortcut: `python3 -c 'exec(sys.stdin.read())'` and `python3 -m code` still run a download, the price of allowing -c and -m; upgrade when a real case shows up.
check_python() {
  local a j c script="" cm=0
  while [ $# -gt 0 ]; do
    a="$1"; shift
    case "$a" in
      --) script="${1:-}"; break ;;
      --*) continue ;;
      -?*)
        for ((j = 1; j < ${#a}; j++)); do
          c="${a:j:1}"
          case "$c" in
            i) inspect=1 ;;
            c | m) cm=1; break 2 ;;
            W | X) ((j + 1 < ${#a})) || [ $# -eq 0 ] || shift; break ;;
          esac
        done
        ;;
      *) script="$a"; break ;;
    esac
  done
  [ "$inspect" = 1 ] && deny "piping a download into a shell"
  [ "$cm" = 1 ] && return 0
  case "$script" in
    "" | - | /dev/stdin | /dev/fd/0 | /proc/self/fd/0) deny "piping a download into a shell" ;;
  esac
  return 0
}

# No `| grep -q`: it exits early, tr dies of SIGPIPE, and pipefail skipped the check.
if [[ "$unquoted" =~ curl|wget ]]; then
  lexed="$(printf '%s' "$cmd" | timeout 4 jq -Rsj --arg mode pipes "$lexer" | tr '\0' '\2')" ||
    deny "too long to check for a download piped into a shell; split it, or write long text with the Write tool"
  IFS=$'\2' read -r -d '' -a toks < <(printf '%s' "$lexed") || true
  [ "${toks[0]:-0}" = 0 ] || deny "piping a download into a shell"
  inspect=0 stage=() stages=0
  for t in "${toks[@]:1}"; do
    [ "$t" = $'\1' ] && stages=$((stages + 1))
  done
  [ "$stages" -le 500 ] || deny "too many pipes after a download to check; split the command"
  for t in "${toks[@]:1}"; do
    if [ "$t" = $'\1' ]; then check_stage "${stage[@]}"; stage=(); else stage+=("$t"); fi
  done
fi
has '\b((ba|z|da|k)?sh|perl|python[\d.]*|eval)\s+(--?[\w-]+\s+)*(<<<\s*)?["'"'"']?\$\(\s*(curl|wget)\b' && deny "running a downloaded script"
has '<\(\s*(curl|wget)\b' && deny "running a downloaded script"
has '\bchmod\s+(-\w*R\w*\s+)+0?777\s+/(\s|$)' && deny "recursive chmod 777 on /"

# Reading secrets: .env files (but not .env.example/.sample/.template/.dist), decrypted agenix
# secrets, and SSH private keys (public .pub keys stay readable).
reader='\b(cat|less|more|head|tail|bat|batcat|cp|mv|scp|rsync|base64|xxd|od|strings|grep|rg|sed|awk|nl|tac|tee|curl|rtk\s+(-\S+\s+)*(read|smart|json|log|diff))\b[^;&|]*'
has "${reader}/run/agenix/" && deny "reading decrypted agenix secrets"
has "${reader}/\\.ssh/id_[\\w-]++(?!\\.pub)" && deny "reading an SSH private key"
has "${reader}(^|[\\s/'\"])\\.env(?!\\.(example|sample|template|dist)\\b)(\\.[\\w-]+)?(?=\$|[\\s'\";|&)])" &&
  deny "reading a .env file (use .env.example, or ask Léon for the value)"

# rtk (claude-env.rtk.enable) has subcommands that run another command out of this guard's sight.
# Its own hook rewrites are not affected: the guard sees what was typed.
has '(^|[;&|(])\s*(\w+=\S*\s+)*rtk\s+(-\S+\s+)*(run|proxy|err|test|summary)(\s|$)' &&
  deny "rtk run/proxy/err/test/summary hides the command from this guard; run the command directly"

# The vault's Keep/ import and .obsidian/ config are never written; reads (rg, cat) stay allowed.
# cp is caught whichever side the path is on: copying Keep notes out spreads their secrets.
# shortcut: a write through python/node or a variable holding the path is not seen; upgrade if one happens.
has '(\b(mv|cp|rm|rmdir|tee|touch|truncate|ln|install|chmod|rsync)\b|\bsed\s+(-\w+\s+)*-i|>)[^;&|]*project-brain/(Keep|\.obsidian)(/|\s|$|["'"'"'])' &&
  deny "writing to project-brain/Keep or .obsidian (Keep is a read-only import; .obsidian is hand-tuned)"

# Force-push: never to main/master, ask otherwise.
#
# The force flags are looked for in the `git push` command itself, not anywhere in the string.
# Reading the whole string as one blob called `rm -f old.log && git push origin main` a force-push
# to main, and so was any commit message containing a space and a + — `jj describe -m 'delta +0'
# && jj git push --bookmark main` was blocked as a force-push, because `\s\+\S` matched the
# message. The branch name is still looked for in the whole command, because `git switch main &&
# git push -f` really is one.
# `|| true`: no match is the common case, and the guard runs under errexit.
push_seg="$(grep -oP '\bgit\s+push\b[^;&|]*' <<<"$cmd" || true)"
if [ -n "$push_seg" ] &&
  grep -qP -- '(^|\s)(-f|--force|--force-with-lease)(\s|=|$)|\s\+[\w./*-]+(:|\s|$)' <<<"$push_seg"; then
  has '\b(main|master)\b' && deny "force-push to main/master"
  ask "force-push rewrites remote history"
fi

# Destructive rm anywhere in the string, including inside `bash -c "..."`.
rm_flags='\brm\s+(-\S+\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\s+(-\S+\s+)*'
has "${rm_flags}[\"']?(/|~|\\\$HOME|\\\$\\{HOME\\})/?\\*?[\"']?(\\s|\$|;|&|\\|)" &&
  deny "recursive rm of / or your home directory"

# ── Per-command rm analysis ─────────────────────────────────────────────────
# shellcheck disable=SC2016,SC2088  # literal ~ and $HOME in the command text, on purpose
expand() {
  local t="$1"
  t="${t#\"}"; t="${t%\"}"; t="${t#\'}"; t="${t%\'}"
  case "$t" in
    "~") t="$home" ;;
    "~/"*) t="$home/${t#\~/}" ;;
    '$HOME'|'${HOME}') t="$home" ;;
    '$HOME/'*) t="$home/${t#\$HOME/}" ;;
    '${HOME}/'*) t="$home/${t#\$\{HOME\}/}" ;;
  esac
  while [ "${#t}" -gt 1 ] && [ "${t%/}" != "$t" ]; do t="${t%/}"; done
  printf '%s' "$t"
}

protected='^(/|/\*|/(bin|boot|etc|home|lib|lib64|nix|opt|root|run|srv|sys|usr|var)(/\*)?|/nix/(store|var)(/\*)?|/etc/nixos(/\*)?)$'

check_rm() { # args: the words of one simple command
  local -a words=("$@")
  local n=${#words[@]} i=0 recursive=0 endopts=0 t
  # skip wrappers (sudo and its flags, env, nice, ...) and VAR=value prefixes
  while [ "$i" -lt "$n" ]; do
    case "${words[$i]}" in
      sudo|doas)
        i=$((i + 1))
        while [ "$i" -lt "$n" ] && [[ "${words[$i]}" == -* ]]; do i=$((i + 1)); done
        ;;
      command|nice|time|nohup|env|*=*) i=$((i + 1)) ;;
      *) break ;;
    esac
  done
  case "${words[$i]:-}" in rm|*/rm) ;; *) return 0 ;; esac
  local -a targets=()
  for t in "${words[@]:$((i + 1))}"; do
    if [ "$endopts" = 0 ] && [ "$t" = "--" ]; then endopts=1; continue; fi
    if [ "$endopts" = 0 ] && [[ "$t" == -* ]]; then
      if [[ "$t" =~ ^-[a-zA-Z]*[rR] || "$t" == --recursive ]]; then recursive=1; fi
      continue
    fi
    targets+=("$t")
  done
  if [ "$recursive" = 0 ]; then return 0; fi
  for t in "${targets[@]}"; do
    t="$(expand "$t")"
    if [ "$t" = "$home" ] || [ "$t" = "$home/*" ]; then deny "recursive rm of your home directory"; fi
    if grep -qP -- "$protected" <<<"$t"; then deny "recursive rm of a system directory ($t)"; fi
    # shellcheck disable=SC2016
    case "$t" in
      *'$'*) ask "recursive rm of a path built from a variable ($t)" ;;
      *..*) ask "recursive rm of a path containing .. ($t)" ;;
      '*') ask "recursive rm of everything in ${cwd:-the current directory}" ;;
      /tmp/*|/var/tmp/*) ;;
      /*)
        if [ -z "$cwd" ] || [[ "$t/" != "$cwd/"* ]]; then
          ask "recursive rm outside the current project ($t)"
        fi
        ;;
    esac
  done
  return 0
}

# Split on ; && || | and newlines, then look at each simple command.
segments="$(sed -E 's/(\|\||&&|;|\|)/\n/g' <<<"$cmd")"
while IFS= read -r seg; do
  read -ra words <<<"$seg" || true
  if [ "${#words[@]}" -gt 0 ]; then check_rm "${words[@]}"; fi
done <<<"$segments"

has '\bxargs\b[^;&|]*\brm\s+(-\S+\s+)*-[a-zA-Z]*[rR]' && ask "recursive rm fed by xargs"

# ── Ask first ───────────────────────────────────────────────────────────────
has '\b(nh\s+os|nixos-rebuild)\s+(switch|boot|test)\b' && ask "activating a new NixOS generation"

exit 0
