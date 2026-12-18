{
  config,
  inputs,
  lib,
  ...
}:
{
  imports = [ inputs.home-manager.darwinModules.home-manager ];

  users.users = lib.mapAttrs (name: _: {
    home = lib.mkDefault "/Users/${name}";
  }) config.home-manager.users;
}
