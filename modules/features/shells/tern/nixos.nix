{ config, lib, ... }:
let
  inherit (lib.liberion.identity) user;
  # Tern's remote service listens on UDP 8376 (QUIC); without it, tailnet
  # clients only reach the host through Stencil's relay.
  remotePort = 8376;
in
{
  # Tern's Linux build is a generic glibc binary.
  programs.nix-ld.enable = true;

  # Starts the user manager, and so tern-remote.service, at boot without a login.
  users.users.${user}.linger = true;

  networking.firewall.interfaces.${config.services.tailscale.interfaceName}.allowedUDPPorts =
    [ remotePort ];
}
