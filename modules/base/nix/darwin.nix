{
  config,
  inputs,
  lib,
  ...
}:
let
  cfg = config.liberion.nix;
in
{
  imports = [ inputs.determinate.darwinModules.default ];

  config = {
    nix.enable = false;

    determinateNix = {
      customSettings = {
        extra-experimental-features = [ "pipe-operators" ];
        extra-substituters = lib.attrNames cfg.caches;
        trusted-substituters = lib.attrNames cfg.caches;
        extra-trusted-public-keys = lib.attrValues cfg.caches;
        trusted-users = [
          "root"
          "@admin"
        ];
      };

      determinateNixd = {
        garbageCollector.strategy = "automatic";
        telemetry.sentry.endpoint = null;
      };
    };

    security.sudo.extraConfig = ''
      Defaults env_keep -= "HOME"
    '';

    launchd.daemons.nix-generations = {
      command = "/nix/var/nix/profiles/default/bin/nix-env --profile /nix/var/nix/profiles/system --delete-generations 30d";
      serviceConfig = {
        StartCalendarInterval = [
          {
            Weekday = 0;
            Hour = 4;
            Minute = 0;
          }
        ];
        ProcessType = "Background";
        LowPriorityIO = true;
        Nice = 19;
      };
    };

    system.activationScripts.postActivation.text = ''
      if launchctl print system/systems.determinate.nix-daemon >/dev/null 2>&1; then
        launchctl kickstart -k system/systems.determinate.nix-daemon
      fi
    '';
  };
}
