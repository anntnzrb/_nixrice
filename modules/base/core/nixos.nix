{
  config,
  inputs,
  lib,
  ...
}:
let
  inherit (lib.liberion.identity) keys sshPort user;
  inherit (config.clan.core.settings) domain machine;
  defaultLocale = "en_US.UTF-8";
  peers = lib.liberion.fleetMembers inputs.self.clan.inventory.machines [
    "archived"
    "wsl"
  ];
in
{
  imports = with inputs.self.nixosModules; [ sshd ];

  # Starts the user manager, and so every user job, at boot without a login.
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

  time.timeZone = "America/Guayaquil";

  i18n = {
    inherit defaultLocale;
    extraLocaleSettings = lib.genAttrs [
      "LC_ADDRESS"
      "LC_IDENTIFICATION"
      "LC_MEASUREMENT"
      "LC_MONETARY"
      "LC_NAME"
      "LC_NUMERIC"
      "LC_PAPER"
      "LC_TELEPHONE"
      "LC_TIME"
    ] (_: defaultLocale);
  };

  documentation.nixos.enable = false;

  programs.command-not-found.enable = lib.mkDefault false;
}
