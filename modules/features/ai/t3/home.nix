{
  config,
  inputs,
  lib,
  osConfig,
  pkgs,
  ...
}:
let
  inherit (pkgs.stdenv.hostPlatform) isDarwin isLinux;
  cfg = config.liberion.ai.t3;

  json = pkgs.formats.json { };
  npx = lib.getExe' pkgs.nodejs "npx";
  gateway = import (
    inputs.self + "/modules/features/ai/cliproxyapi/endpoint.nix"
  ) osConfig.clan.core.settings.domain;
  settings = pkgs.linkFarm "t3-settings" [
    {
      name = "settings.json";
      path = json.generate "t3-settings.json" cfg.settings;
    }
    {
      name = "client-settings.json";
      path = json.generate "client-settings.json" {
        followUpBehavior = "steer";
        sendShortcut = "enter";
        composerRichTextEnabled = true;
        confirmThreadArchive = false;
        confirmThreadDelete = true;
        confirmThreadUnpin = false;
        wordWrap = true;
        diffLayout = "stacked";
        timestampFormat = "24-hour";
        browserLinkTarget = "app";
      };
    }
  ];
  t3ctl = [
    (lib.getExe (
      lib.liberion.pythonScript pkgs {
        name = "t3ctl";
        script = ./cli.py;
        runtimeEnv = lib.optionalAttrs (
          config.liberion.cli.git.githubTokenFile != null
        ) { T3_GH = lib.getExe config.programs.gh.package; };
        deps = [ (inputs.self + "/lib/merge_settings.py") ];
      }
    ))
  ];
  flags = [
    # Moving to an older channel head needs `t3 update --allow-downgrade` by hand.
    "--channel"
    "stable"
    "--settings"
    "${settings}/settings.json"
    "--gateway"
    gateway
    "--npx"
    npx
  ]
  ++ lib.optionals (cfg.managementKeyFile != null) [
    "--management-key"
    cfg.managementKeyFile
  ];
  telemetry.T3CODE_TELEMETRY_ENABLED = "false";
in
{
  imports = [
    inputs.self.homeModules.ai-agents
    (lib.liberion.userJob {
      name = "t3-update";
      description = "Install or update T3 Code when no thread runs";
      schedule = 3600;
      startup = 300;
      timeout = 900;
      command = t3ctl ++ [ "update" ] ++ flags;
    })
    (lib.liberion.userJob {
      name = "t3-sync";
      description = "Apply T3 Code settings and Claude models from the gateway catalog";
      schedule = 900;
      startup = 300;
      command = t3ctl ++ [ "sync" ] ++ flags;
    })
    # A link dies after 30 unused days and the job fails under 14 days left. 68
    # hours, not 72, moves each run to another time of day, so a laptop that
    # sleeps at one of them is awake at the next. The later start leaves the
    # first update time to restart the server.
    (lib.liberion.userJob {
      name = "t3-links";
      description = "Keep the T3 Code links to other machines alive";
      schedule = 244800;
      startup = 1200;
      timeout = 600;
      command = t3ctl ++ [ "links" ] ++ flags;
    })
  ];

  options.liberion.ai.t3 = {
    managementKeyFile = lib.liberion.module.mkOpt' (lib.types.nullOr lib.types.str) null;
    settings = lib.liberion.module.mkOpt' json.type { };
  };

  config = {
    liberion.ai.t3.settings = import ./settings.nix;
    home = {
      sessionVariables = telemetry;
      file.".t3/service.env" = lib.mkIf isDarwin {
        text = lib.generators.toKeyValue { } telemetry;
      };
    };
    xdg.configFile."systemd/user/t3code.service.d/telemetry.conf" =
      lib.mkIf isLinux
        {
          text = lib.generators.toINI { listsAsDuplicateKeys = true; } {
            Service.Environment = lib.liberion.systemdEnv telemetry;
          };
        };
    liberion.maintenance.tasks.t3.command = t3ctl ++ [ "prune" ] ++ flags;
  };
}
