{
  config,
  pkgs,
  lib,
  ...
}:

# Claude Code "modes": /normal, /rapid, /council, /roblox.
#
# Claude Code cannot repaint its own TUI, so a mode is a Kitty window layout built *around* the
# live session with `kitten @` remote control (modules/home/kitty.nix sets allow_remote_control).
# The chat pane is never closed or restarted — panes are added beside it and torn down again.
#
# Three tools:
#   claude-mode  layout engine (bash + kitten @)
#   cmode        the panes themselves (one Textual app per subcommand)
#   brain-sync   projects + their docs -> Obsidian vault, which the brain pane reads
#   brain-graph  the vault -> graph-data.js, the data of the Brain HUD page (claude-mode hud)
#   obsidian-graph  Obsidian's graph (whole vault, or one project) through Obsidian's own CLI;
#                   also the handler of cmode-graph://<project> links
let
  # Same pattern as tools.nix: sources live in ./scripts so they are testable outside Nix.
  py =
    name: libs: file:
    pkgs.writers.writePython3Bin name {
      libraries = libs;
      flakeIgnore = [
        "E501"
        "W503"
        "E203" # black formats slices as `a[i : i + 2]`; flake8 disagrees, black wins
      ];
    } (lib.removePrefix "#!/usr/bin/env python3\n" (builtins.readFile file));

  # pyyaml (MIT) reads docs/project-state.yaml for the TODO tab's Claude backlog.
  cmodeRaw = py "cmode" [
    pkgs.python3Packages.textual
    pkgs.python3Packages.pyyaml
  ] ./scripts/cmode.py;
  # pyyaml reads the optional brain-map.yaml (groups, links, status per repo).
  brainSyncRaw = py "brain-sync" [ pkgs.python3Packages.pyyaml ] ./scripts/brain_sync.py;

  # Standard library only. The wrapper tells it where the page and its vendored force-graph
  # (MIT, licence text beside it) live in the store; it copies them next to graph-data.js, because
  # the page must load that file by <script src> from the same directory (file:// blocks fetch).
  brainGraph = pkgs.symlinkJoin {
    name = "brain-graph";
    paths = [ (py "brain-graph" [ ] ./scripts/brain_graph.py) ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = "wrapProgram $out/bin/brain-graph --set BRAIN_HUD_ASSETS ${./scripts/hud}";
  };

  # Both shell out, and a Python writer gets no PATH of its own: cmode needs curl for the
  # USD→EUR rate, git/jj for repo state and xdg-open for Obsidian; brain-sync needs git.
  wrap =
    drv: name: deps:
    pkgs.symlinkJoin {
      inherit name;
      paths = [ drv ];
      nativeBuildInputs = [ pkgs.makeWrapper ];
      postBuild = "wrapProgram $out/bin/${name} --prefix PATH : ${lib.makeBinPath deps}";
    };

  cmode = wrap cmodeRaw "cmode" (
    with pkgs;
    [
      curl
      git
      jujutsu
      xdg-utils
      kitty # `kitten @ send-text` types into the prompt; `kitten @ launch` starts a backlog session
      libnotify # the tasks pane's "Needs you" notification
    ]
  );
  # The native tasks pane (native/cmode-tasks, MIT; crossterm and serde_json are MIT/Apache-2.0).
  # Same job as `cmode tasks`, ~2 MiB instead of ~52 MiB. kitten and notify-send as for cmode.
  cmodeTasksRaw = pkgs.rustPlatform.buildRustPackage {
    pname = "cmode-tasks";
    version = "0.1.0";
    # target/ is a local build directory, and would change the hash on every cargo run.
    src = lib.cleanSourceWith {
      src = ../../native/cmode-tasks;
      filter = path: _: baseNameOf path != "target";
    };
    cargoLock.lockFile = ../../native/cmode-tasks/Cargo.lock;
  };
  cmodeTasks = wrap cmodeTasksRaw "cmode-tasks" (
    with pkgs;
    [
      kitty
      libnotify
    ]
  );
  # procps for the pgrep that checks whether Obsidian is running before editing its config.
  brainSync = wrap brainSyncRaw "brain-sync" (
    with pkgs;
    [
      git
      procps
    ]
  );

  # Obsidian itself and its CLI are the host's (Obsidian is unfree), so only jq and timeout come
  # from here; hyprctl and obsidian-cli are looked up on the PATH the script is started with.
  obsidianGraph = pkgs.writeShellApplication {
    name = "obsidian-graph";
    runtimeInputs = [
      pkgs.jq
      pkgs.coreutils
    ];
    # No errexit: every failure is a probe with its own one-line message.
    bashOptions = [ "nounset" ];
    text = builtins.readFile ./scripts/obsidian-graph.sh;
  };

  # `cmode` must be on PATH for the panes to start, and `kitten` talks to the running Kitty.
  claudeMode = pkgs.writeShellApplication {
    name = "claude-mode";
    runtimeInputs = [
      pkgs.kitty
      pkgs.jq
      cmode
      cmodeTasks
      brainGraph
    ];
    # No errexit: the script is full of probes where a non-zero exit is a normal answer.
    bashOptions = [
      "nounset"
      "pipefail"
    ];
    text = builtins.readFile ./scripts/claude-mode.sh;
  };
in
# Kitty-only: every layout is driven by `kitten @`, so this is opt-in (claude-env.modes.enable).
lib.mkIf config.claude-env.modes.enable {
  home.packages = [
    claudeMode
    cmode
    cmodeTasks
    brainSync
    brainGraph
    obsidianGraph
  ];

  # cmode-graph://<project> links (HUD, notes, chat) open that project's graph in Obsidian.
  xdg.desktopEntries.cmode-graph = {
    name = "cmode-graph";
    exec = "${obsidianGraph}/bin/obsidian-graph %u";
    mimeType = [ "x-scheme-handler/cmode-graph" ];
    noDisplay = true;
    terminal = false;
  };
  # Only takes effect on a host that has xdg.mimeApps.enable = true; this module must not take
  # over a friend's mimeapps.list by enabling it.
  xdg.mimeApps.defaultApplications."x-scheme-handler/cmode-graph" = [ "cmode-graph.desktop" ];

  # Keep the vault's graph current without anyone remembering to run brain-sync. It only rewrites
  # its own generated notes, so running it while Obsidian is open is safe. A map edit syncs
  # seconds later (the .path unit); the hourly timer catches what no single file shows: new repos
  # and changed repo docs. Never watch the vault itself: brain-sync writes there and would loop.
  systemd.user.services.brain-sync = {
    Unit.Description = "Mirror projects into the project-brain Obsidian vault";
    Service = {
      Type = "oneshot";
      # Lets an editor's burst of saves land first; triggers during the wait merge into this run.
      ExecStartPre = "${pkgs.coreutils}/bin/sleep 2";
      ExecStart = "${brainSync}/bin/brain-sync";
      Nice = 10;
    };
  };
  # PathChanged fires on an in-place save and on a temp-file-then-rename save (both measured).
  # A half-written map is harmless: invalid YAML makes brain-sync exit before it writes anything.
  systemd.user.paths.brain-sync = {
    Unit.Description = "Run brain-sync when brain-map.yaml changes";
    Path.PathChanged = "%h/Projects/docs/brain-map.yaml";
    Install.WantedBy = [ "paths.target" ];
  };
  systemd.user.timers.brain-sync = {
    Unit.Description = "Run brain-sync hourly";
    Timer = {
      OnCalendar = "hourly";
      Persistent = true; # a laptop that was asleep catches up on wake
      RandomizedDelaySec = "15m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # The HUD shows "updated N s ago", so something has to keep the data fresh while it is open.
  # Only once claude-mode hud has created the runtime directory in this boot; otherwise a no-op.
  systemd.user.services.brain-graph = {
    Unit = {
      Description = "Refresh the Brain HUD data (graph-data.js)";
      ConditionPathExists = "%t/brain-hud";
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${brainGraph}/bin/brain-graph";
      Nice = 10;
    };
  };
  systemd.user.timers.brain-graph = {
    Unit.Description = "Refresh the Brain HUD data every two minutes";
    Timer = {
      OnBootSec = "2min";
      OnUnitActiveSec = "2min";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # `cmode sessions restore` can only reopen what was written down before the crash, so the set of
  # open sessions (folder, workspace, launch flags) is saved every minute while they run.
  systemd.user.services.claude-sessions = {
    Unit.Description = "Record the open Claude sessions for cmode sessions restore";
    Service = {
      Type = "oneshot";
      ExecStart = "${cmode}/bin/cmode sessions save";
      Nice = 10;
    };
  };
  systemd.user.timers.claude-sessions = {
    Unit.Description = "Save the open Claude sessions every minute";
    Timer = {
      OnStartupSec = "1min";
      OnUnitActiveSec = "1min";
      AccuracySec = "10s";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- the four modes --------------------------------------------------------
  # All four are `disable-model-invocation: true`: switching Léon's layout is his call, never a
  # side effect of something Claude decided to do.

  home.file.".claude/skills/normal/SKILL.md".text = ''
    ---
    name: normal
    description: Collapse every mode pane — back to the plain Claude Code terminal
    disable-model-invocation: true
    allowed-tools: Bash
    ---
    Run `claude-mode normal`. It closes only the panes a mode created, never this session.
    Report the result in one line. Do not explain anything further.
  '';

  home.file.".claude/skills/rapid/SKILL.md".text = ''
    ---
    name: rapid
    description: Rapid-fire one-tap questions while a background agent keeps building
    disable-model-invocation: true
    allowed-tools: Bash, Agent, SendMessage, AskUserQuestion, Read, Edit, Write, Glob, Grep, TodoWrite
    ---
    Goal: $ARGUMENTS

    Keep Léon answering quick questions while real work happens in the background. He must never
    wait on you, and the agent must never wait on him.

    1. Run `claude-mode rapid` so the task feed is visible beside the chat.
    2. **Opening burst.** One AskUserQuestion call with 3-4 questions — the ones where a wrong
       guess would waste the most work. Options only; he should not have to type.
    3. **Dispatch.** Spawn ONE background agent (Agent tool, `subagent_type` matching the work)
       with the goal and every answer so far. Tell it to build, test, and report back both its
       progress and any decision that is blocking it.
       Then create TodoWrite tasks for the agent's work yourself, one per build step it reports
       (4-8 items); mark them in_progress/completed as reports arrive. The feed beside the chat
       shows only this session's tasks, so it stays empty otherwise.
    4. **The loop**, repeating until he stops it:
       a. Ask the next question immediately — do not wait for the agent to report.
       b. The moment he answers, SendMessage that answer to the agent, saying what it changes.
       c. Ask the next question in the same turn. Never end a turn without a question pending.
    5. **Question discipline** — this is the whole point, so hold to it:
       - One tap: 2-4 concrete options, your recommendation first.
       - Never ask what the repo, the code or the agent could tell you. Go look instead.
       - Every question must change something being built right now. No trivia, no preferences
         you will not act on.
       - Before each question, one short line on what his last answer changed.
       - Prefer whatever the agent flagged as blocking.
    6. **Stopping.** He says "end rapid", "stop questions" or similar — or the agent reports the
       work is production ready:
       - Stop asking at once.
       - Let the agent finish. Wait for its final report; never kill it mid-task.
       - Leave the layout alone unless he asks for `/normal`.
       - Report: what shipped, which of his answers decided what, and what is still open.
  '';

  home.file.".claude/skills/roblox/SKILL.md".text = ''
    ---
    name: roblox
    description: Roblox game work — Studio/MCP/Rojo state beside the chat, and the live game tree
    disable-model-invocation: true
    allowed-tools: Bash, Read, Edit, Write, Glob, Grep, TodoWrite, AskUserQuestion
    ---
    Goal: $ARGUMENTS

    1. Run `claude-mode roblox`. It builds the layout around this live session:

           ┌──────────────────────────────┐
           │ CLAUDE·TASKS                 │
           ├───────────────┬──────────────┤
           │ ▸ the chat    │ ROBLOX·      │
           │   (you type   │   STUDIO     │
           │    here)      │              │
           └───────────────┴──────────────┘

       The ROBLOX pane shows Studio, the MCP toggle, `rojo serve` and this project's
       `.mcp.json`, plus the Luau tree Rojo is syncing. Its keys: `o` opens Studio, `j` starts or
       stops `rojo serve`, `d` runs the full `roblox-doctor`, `s` sends the highlighted path to
       the prompt. Do not list those keys back to Léon — they are on screen.
    2. **Check the connection before promising anything.** Run `roblox-doctor`. The four things
       that must line up are Studio running, the MCP toggle on, the Rojo plugin installed and
       `Roblox_Studio` in this project's `.mcp.json`. If the doctor says Studio is not running,
       start it with `roblox-studio` and wait — the first launch after an update sits for about
       40 seconds on a cold WebView2 cache and looks frozen. Never launch it twice.
    3. **Do you actually have the tools?** The `Roblox_Studio` MCP server only loads at Claude
       Code startup. If `/mcp` does not list it, say so and tell Léon to restart the session in
       this directory — do not fake it with file edits and call the game tested.
    4. **Work through Studio, not around it.** With the tools live, prefer them over guessing:
       `inspect_instance` and `search_game_tree` to see what is really there, `execute_luau` to
       try something in the open place, `start_stop_play` plus `get_console_output` to test, and
       `screen_capture` to look at the result yourself before claiming it works.
    5. **Source of truth is `src/`, not the place file.** Edit files on disk and let Rojo sync
       them; never write a change only into the live DataModel, and never commit a `.rbxl`.
       `selene src` lints and `stylua src` formats — run both before you say you are done.
    6. Report what changed, what you verified in the running game, and what is still unproven.
  '';

  home.file.".claude/skills/council/SKILL.md".text = ''
    ---
    name: council
    description: Seat several agents on a goal together, regrouping so they critique each other
    disable-model-invocation: true
    allowed-tools: Bash, Agent, SendMessage, AskUserQuestion, Read, Write, Edit, Glob, Grep, TodoWrite
    ---
    Goal: $ARGUMENTS

    You are the chair, not a member. You never argue a position — you dispatch, collect, make them
    read each other, and report.

    1. **The goal.** If $ARGUMENTS is empty or vague, settle it in at most two AskUserQuestion
       calls, then state the goal in one sentence and move on.
    2. Run `claude-mode council`. It prints the path of the council state file; keep it.
    3. **Seat the council.** Three agents unless Léon said otherwise. Give each a distinct remit
       and a genuinely different angle so they are not three copies of you — for example one who
       builds the obvious thing, one whose job is to find what breaks it, and one who has to make
       it fit what already exists. Write the roster to the state file with the Write tool:
       `{"session_id": "...", "goal": "...", "round": 1, "agents": [{"name": "...", "status": "working", "stance": ""}]}`
       so the COUNCIL pane shows it. `session_id` is the output of `echo $CLAUDE_CODE_SESSION_ID`;
       without it the pane ignores the file. Keep it in every later write.
    4. **Round.** Dispatch all agents in ONE message so they run concurrently. Each returns: what
       it did, what it recommends, its biggest doubt, and where it needs another agent.
    5. **Regroup** after every round — this is the part that earns the cost:
       - Update the state file: each agent's status and a one-line stance.
       - Send every agent a digest of the others' findings via SendMessage, and ask it to say
         plainly where it now agrees, where it still disagrees and why, and what it will change.
       - Collect the replies. Name the real disagreements; never average them into mush.
    6. **Léon's calls.** When a disagreement is his to settle (scope, cost, taste, risk), bring it
       with AskUserQuestion — the positions as options, each labelled with who argued it. Do not
       settle those yourself.
    7. **Next round or finish.** Run another round while rounds are still changing the answer.
       Stop when they converge, when he says stop, or when the next round would only restate the
       last. Then: the decision, who dissented and on what, and what got built.
    8. Mark every agent `done` in the state file when the council rises.
  '';
}
