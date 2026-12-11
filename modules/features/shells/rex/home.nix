{
  inputs,
  lib,
  osConfig ? { },
  pkgs,
  ...
}:
let
  inherit (lib.liberion.identity) sshPort user;
  machine = osConfig.clan.core.settings.machine.name or null;
  domain = osConfig.clan.core.settings.domain;
  peers = lib.liberion.fleetMembers inputs.self.clan.inventory.machines [
    "archived"
    "wsl"
  ];
  remoteHosts = lib.remove machine peers;
  hostDeclarations = lib.concatMapStringsSep "\n" (
    host:
    let
      endpoint = lib.liberion.sshEndpoint {
        inherit user domain;
        name = host;
        port = sshPort;
      };
    in
    "rex.host { label = ${builtins.toJSON host}, endpoint = ${builtins.toJSON endpoint} }"
  ) remoteHosts;
in
{
  imports = [ inputs.rex.homeManagerModules.default ];

  programs.rex = {
    enable = true;
    config = lib.mkIf (builtins.elem machine peers) (hostDeclarations + "\n");
  };

  services.rex.enable = pkgs.stdenv.hostPlatform.isLinux;
}
