{
  config,
  pkgs,
  lib,
  ...
}:

# Claude Code security policy, as managed settings (/etc/claude-code/managed-settings.json).
#
# Managed settings sit above user, project and local settings: their hooks always run and their
# deny rules cannot be overridden by an allow anywhere else. Hooks from other levels still run too
# (they merge), so the user-level hooks in modules/home/settings.nix keep working.
# Never set allowManagedHooksOnly / allowManagedPermissionRulesOnly here — that would silently
# switch off every user and project hook and permission rule.
let
  guard = pkgs.writeShellApplication {
    name = "claude-guard";
    runtimeInputs = with pkgs; [
      jq
      gnugrep
      gnused
      coreutils
    ];
    text = builtins.readFile ./claude-code/guard.sh;
  };

  # A second hook beside the guard, in its own script, so the two change independently. It
  # refuses a commit that would hold a credential; jj never runs git hooks, so this is where
  # the commits of a Claude session are seen. Rules: ./claude-code/gitleaks.toml (gitleaks, MIT).
  secretGate = pkgs.writeShellApplication {
    name = "claude-secret-gate";
    runtimeInputs = with pkgs; [
      jq
      gnugrep
      coreutils
      git
      gitleaks
      jujutsu
    ];
    text = ''
      export SECRET_GATE_CONFIG=${./claude-code/gitleaks.toml}
    ''
    + builtins.readFile ./claude-code/secret-gate.sh;
  };

  policy = {
    hooks.PreToolUse = [
      {
        matcher = "Bash";
        hooks = [
          {
            type = "command";
            command = "${guard}/bin/claude-guard";
            timeout = 10;
          }
          {
            type = "command";
            command = "${secretGate}/bin/claude-secret-gate";
            timeout = 20;
          }
        ];
      }
    ];
    # `//` = absolute path, `~/` = home (a single leading `/` would be relative to this file).
    # Read denies also stop Edit/Write on these paths; the guard covers cat/grep/cp via Bash.
    permissions.deny = [
      "Read(//**/.env)"
      "Read(//**/.env.local)"
      "Read(//**/.env.production)"
      # Named variants, not `.env.*`, which would also block .env.example.
      "Read(//**/.env.development)"
      "Read(//**/.env.staging)"
      "Read(//**/.env.test)"
      "Read(//**/.env.dev)"
      "Read(//**/.env.prod)"
      "Read(//**/.env.*.local)"
      "Read(//run/agenix/**)"
      "Read(~/.ssh/id_*)"
      # Tokens Claude Code, MCP servers, gh, docker and gpg keep in the home directory. The
      # .claude.json glob covers its .backup and .tmp copies, which hold older MCP env values.
      "Read(~/.claude/.credentials.json)"
      "Read(~/.claude.json*)"
      "Read(~/.mcp-auth/**)"
      "Read(~/.config/gh/hosts.yml)"
      "Read(~/.docker/config.json)"
      "Read(~/.gnupg/**)"
      # Prints the GitHub token into the transcript; `gh auth status` stays allowed.
      "Bash(gh auth token*)"
      # The vault's Keep import (some notes hold secrets) and its hand-tuned Obsidian config.
      # `Edit(path)` covers Write and NotebookEdit too; a `Write(path)` rule would match nothing.
      "Edit(~/project-brain/Keep/**)"
      "Edit(~/project-brain/.obsidian/**)"
    ];
    # Writes to the shared Jira and Confluence land in front of the whole crew, so they are
    # asked here rather than at user level: `ask` outranks an `allow`, and a managed rule
    # survives the "don't ask again" click that a user-level rule would not.
    # Reads stay silent on purpose — everyone touches the board daily.
    # Revisit when the Atlassian MCP server gains write tools; this list is not a wildcard.
    permissions.ask = [
      "mcp__atlassian__addOrEditJiraIssueComment"
      "mcp__atlassian__createJiraIssue"
      "mcp__atlassian__editJiraIssue"
      "mcp__atlassian__transitionJiraIssue"
      "mcp__atlassian__createConfluenceContent"
      "mcp__atlassian__updateConfluenceContent"
      "mcp__atlassian__addGraphContext"
      "mcp__atlassian__executeWrite"
      "mcp__atlassian__executeDestructive"
      # claude.ai connectors: the tools that reach other people (mail, invites, shares) or move
      # money. A bare server name asks for every tool of that server; nothing here uses them.
      "mcp__claude_ai_Gmail__send_message"
      "mcp__claude_ai_Gmail__reply"
      "mcp__claude_ai_Gmail__forward"
      "mcp__claude_ai_Google_Calendar__create_event"
      "mcp__claude_ai_Google_Calendar__update_event"
      "mcp__claude_ai_Google_Calendar__delete_event"
      "mcp__claude_ai_Google_Calendar__respond_to_event"
      "mcp__claude_ai_Google_Drive__share_file"
      "mcp__claude_ai_Stripe"
      "mcp__claude_ai_Intuit_QuickBooks"
    ];
    # No session can switch to bypassPermissions (--dangerously-skip-permissions), which would
    # skip every ask above. cmode and the away runs use plan and auto only.
    permissions.disableBypassPermissionsMode = "disable";
  };
in
{
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON policy;
  # Where a repo's own .gitleaks.toml points `[extend] path` to keep the shared rules.
  environment.etc."claude-code/gitleaks.toml".source = ./claude-code/gitleaks.toml;

  # On PATH so `just test-guard` can also exercise the built binary.
  environment.systemPackages = [
    guard
    secretGate
  ];
}
