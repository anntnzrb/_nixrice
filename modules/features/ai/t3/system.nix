{
  config,
  inputs,
  lib,
  ...
}@args:
{
  imports = [
    inputs.self."${args._class}Modules".tailscale
    (inputs.self + "/modules/features/ai/cliproxyapi/management-key.nix")
  ];

  home-manager.users.${lib.liberion.identity.user}.liberion.ai.t3.managementKeyFile =
    config.clan.core.vars.generators.cliproxyapi-management.files.key.path;

  liberion.network.tailscale.expose.t3 = {
    port = 8443;
    target = "http://127.0.0.1:3773";
  };
}
