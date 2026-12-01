{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.home) homeDirectory;
  cfg = config.liberion.ai.paseo;
  json = pkgs.formats.json { };
  port = toString (import ./port.nix);
  wrapper = "${homeDirectory}/.local/bin/paseo";
in
{
  imports = [
    inputs.self.homeModules.ai-agents
    # Loopback only; on NixOS the system module publishes it to the tailnet.
    # Launch overrides take precedence over ~/.paseo/config.json.
    (lib.liberion.userService {
      name = "paseo";
      description = "Paseo agent daemon";
      inherit (cfg) autostart;
      command = [
        wrapper
        "daemon"
        "run"
      ];
      environment = {
        PASEO_LISTEN = "127.0.0.1:${port}";
        PASEO_RELAY_ENABLED = "false";
        PASEO_WEB_UI_ENABLED = "true";
        PASEO_HOSTNAMES = ".ts.net";
        PASEO_TRUSTED_PROXIES = "loopback";
      };
    })
    (lib.liberion.idleRestartJob {
      service = "paseo";
      kind = "paseo";
      inherit wrapper;
    })
    (lib.liberion.mergeSettingsJob {
      name = "paseo-sync";
      description = "Apply declared settings to the Paseo daemon configuration";
      target = "${homeDirectory}/.paseo/config.json";
      reload = "${wrapper} daemon reload";
      declared = cfg.settings;
    })
  ];

  options.liberion.ai.paseo = {
    autostart = lib.liberion.module.mkOptEnabled';
    settings = lib.liberion.module.mkOpt' json.type { };
  };

  config = lib.mkIf (!cfg.autostart) {
    assertions = [
      {
        assertion = pkgs.stdenv.hostPlatform.isLinux;
        message = "liberion.ai.paseo.autostart = false is only implemented for systemd";
      }
    ];
    systemd.user.services = {
      # `systemctl restart` would start a stopped daemon.
      paseo-update.Service.ExecCondition = "${pkgs.systemd}/bin/systemctl --user is-active --quiet paseo.service";
    };
  };
}
