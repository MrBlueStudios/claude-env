# Evaluation test: does claude-env still evaluate as a consumer on NixOS/home-manager 25.05?
# Run with: just test   (nix eval only; nothing is built or switched)
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.05";
    home-manager = {
      url = "github:nix-community/home-manager/release-25.05";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    claude-env = {
      url = "path:../..";
      inputs.claude-web-stack.follows = "web-stack";
    };
    web-stack = {
      url = "path:../web-stack-stub";
      flake = false;
    };
  };
  outputs =
    { nixpkgs, home-manager, claude-env, ... }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
      hm = extra: home-manager.lib.homeManagerConfiguration {
        inherit pkgs;
        modules = [ claude-env.homeManagerModules.default extra ];
      };
    in
    {
      # A base-tier friend on a fresh machine: no modes, no company connectors.
      homeConfigurations.base = hm {
        home.username = "crewfriend"; home.homeDirectory = "/home/crewfriend"; home.stateVersion = "25.05";
        claude-env.user.name = "Crew Friend";
      };
      # Blitsol tier with everything switched on.
      homeConfigurations.blitsol = hm {
        home.username = "testuser"; home.homeDirectory = "/home/testuser"; home.stateVersion = "24.11";
        claude-env = {
          user.name = "Léon"; tier = "blitsol"; modes.enable = true;
          user.notes = "- Home directory: /home/testuser";
          inbox.authors = { fixture-login = "friend-a"; };
        };
      };
      # Every option this module has, switched on at once, so that `just test-build` builds every
      # derivation it can produce. base and blitsol between them leave some unbuilt: the opt-in
      # MCP modules, and anything reachable only with a path set. A derivation nothing builds is
      # a derivation nothing checks — which is how a failing check phase reached a laptop once.
      homeConfigurations.everything = hm {
        home.username = "testuser"; home.homeDirectory = "/home/testuser"; home.stateVersion = "24.11";
        claude-env = {
          user.name = "Léon"; tier = "blitsol"; modes.enable = true;
          mcp = {
            modules = {
              nix = true; legal = true; trading = true; seo = true; sentry = true; firecrawl = true;
            };
            layaPath = "/home/testuser/Projects/Laya_And_CLM-MCPs";
          };
        };
      };
      nixosConfigurations.guard = nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        modules = [ claude-env.nixosModules.default {
          fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };
          boot.loader.grub.enable = false; system.stateVersion = "24.11";
        } ];
      };
    };
}
