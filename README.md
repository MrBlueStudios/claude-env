# claude-env

One Claude Code environment for the crew's NixOS laptops: every MCP server, skill, agent, hook
and guardrail available in every project folder, managed by home-manager. You bring nixpkgs and
home-manager (25.05 or 26.05 both evaluate); this flake only exports modules.

`claude-web-stack`, the web-design playbook, is a **private** input fetched over SSH: you need
an accepted GitHub invitation to it and an SSH key on your GitHub account, or the lock step fails
with `Permission denied (publickey)`. `docs/guide.md` has the details.

## Use it

```nix
# flake.nix
inputs.claude-env.url = "github:MrBlueStudios/claude-env";
# optional: if you already pin claude-web-stack, share the pin
inputs.claude-env.inputs.claude-web-stack.follows = "claude-web-stack";
```

```nix
# home-manager
{ inputs, ... }: {
  imports = [ inputs.claude-env.homeManagerModules.default ];
  claude-env.user.name = "Your Name"; # how Claude addresses you in ~/.claude/CLAUDE.md
  claude-env.tier = "base";          # "blitsol" adds the company cloudflare server (own OAuth login, no secrets)
  claude-env.modes.enable = false;   # Kitty-only /council, /rapid, ... layouts; opt in if you run Kitty
  claude-env.user.notes = ''
    - Home directory: /home/you
    - Your laptop model and desktop
  '';
}
```

```nix
# NixOS (the managed PreToolUse guard; deny rules for .env, /run/agenix, SSH keys)
{ inputs, ... }: {
  imports = [ inputs.claude-env.nixosModules.default ];
}
```

T3 Code (MIT, web and phone app for agent sessions) comes with the same NixOS import, off until:

```nix
claude-env.t3code.enable = true; # 3.6 GiB; t3, t3code-desktop and /etc/t3code/policy.json
# nixos-25.05/26.05 hosts have no t3code, so take it from nixos-unstable:
nixpkgs.overlays = [ (_: _: { t3code = pkgs-unstable.t3code; }) ];
```

The policy starts new threads in Supervised and turns telemetry off; check it with `t3 policy show`.
In T3, pin a thread and send `$ceo` to make it the one that hands work to the others. Pair the
phone over Tailscale, not T3 Connect, which is not end-to-end encrypted. The mobile app has its
own crash-report and trace switches, under Settings → About → Diagnostics.

`inputs` comes from your own config: pass it with `specialArgs = { inherit inputs; }` on the
NixOS system and `home-manager.extraSpecialArgs = { inherit inputs; }`, or the build fails with
`argument 'inputs' is not externally provided`.

If the switch stops with `Existing file '…' would be clobbered`, move that file out of `~/.claude`
or set `home-manager.backupFileExtension = "backup"`; home-manager never overwrites a file it
does not own.

Then `claude mcp list` after the first switch: the module writes the user-scope `mcpServers`
block of `~/.claude.json` itself, so there is nothing to run by hand. The set depends on
`claude-env.tier` and the `claude-env.mcp.modules.*` flags; anything registered by hand is
removed and saved to `~/.claude/removed-mcp-servers.json`. `just plugins-check` reports the
same kind of drift for plugins and skills.

## What is in here

| Path | What |
|---|---|
| `modules/home/` | home-manager module: hooks, settings, tools, MCP servers, agents, skills, modes, CLAUDE.md |
| `modules/home/options.nix` | the knobs: `claude-env.tier`, `claude-env.modes.enable`, `claude-env.rtk.enable`, `claude-env.user.*` |
| `modules/system/guard.nix` | NixOS module writing `/etc/claude-code/managed-settings.json` |
| `modules/system/t3code.nix` | NixOS module for T3 Code and its managed policy (opt-in) |
| `docs/guide.md` | the friend-facing guide: install, the tiers, what everything is for, the first hour |
| `docs/enrolment.md` | adding and removing a Blitsol-tier friend, including how to revoke properly |
| `docs/mcp-audit.md` | which MCP servers made it into base, blitsol or an opt-in module, and why |
| `docs/project-state.yaml` | source of truth for the build board |
| `research/` | the decisions behind the design, one file per question |

## Rules

- English everywhere in this repo: code, comments, notifications. Dutch only in shipped product copy.
- Nothing personal lands here. Names, machines and company credentials stay in your own config or in agenix.
- Prefer a CLI over an MCP server when the CLI already does the job (see `docs/mcp-audit.md`).

## Licence

Apache-2.0, copyright 2026 Léon Blaauw: see `LICENSE` and `NOTICE`. Vendored third-party files keep
their own (MIT) licences, which sit next to them.
