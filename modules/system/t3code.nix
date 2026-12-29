{
  config,
  pkgs,
  lib,
  ...
}:

# T3 Code (pingdotgg/t3code, MIT): one app, web and phone, for agent sessions. Opt-in, because
# the closure is 3.6 GiB. Trial and verdict: crew-vault Ideas/agent-cockpit-t3code.md.
let
  cfg = config.claude-env.t3code;
in
{
  options.claude-env.t3code = {
    enable = lib.mkEnableOption "T3 Code, with a managed policy: Supervised by default, telemetry off";
    # nixos-25.05 and 26.05 have no t3code; such a host overlays it from nixos-unstable.
    package = lib.mkPackageOption pkgs "t3code" { };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
    # T3 refuses to start on a key it does not know: run `t3 policy check` on any change here.
    environment.etc."t3code/policy.json".text = builtins.toJSON {
      schemaVersion = 1;
      organization = "claude-env";
      # T3's own default is full-access. Unlocked: a thread can still be switched by hand.
      settings.defaultRuntimeMode = {
        value = "approval-required";
        locked = false;
      };
      limits.telemetry = false;
    };
  };
}
