{ config, lib, ... }:
let
  userName = lib.liberion.identity.user;
in
{
  home-manager.users.${userName}.systemd.user.sessionVariables.SOPS_AGE_KEY_FILE =
    config.clan.core.vars.generators.admin-age.files.key.path;
}
