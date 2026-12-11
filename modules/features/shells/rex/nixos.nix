{
  config,
  inputs,
  lib,
  ...
}:
let
  inherit (lib.liberion.identity) keys sshPort user;
  inherit (config.clan.core.settings) domain machine;
  peers = lib.liberion.fleetMembers inputs.self.clan.inventory.machines [
    "archived"
    "wsl"
  ];
in
{
  users.users.${user}.linger = true;

  programs.ssh.knownHosts.beirut = lib.mkIf (builtins.elem machine.name peers) {
    hostNames = [
      (lib.liberion.bracketedHostPort {
        inherit domain;
        name = "beirut";
        port = sshPort;
      })
    ];
    publicKey = keys.beirutHost;
  };
}
