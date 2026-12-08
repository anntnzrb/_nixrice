{
  config,
  inputs,
  lib,
  ...
}:
let
  inherit (lib.liberion.identity) sshPort user;
  cfg = config.liberion.desktop.rex-desktop;
  hostDeclarations = lib.concatMapStringsSep "\n" (
    host:
    let
      endpoint = "ssh://${user}@${host}:${toString sshPort}";
    in
    "rex.host { label = ${builtins.toJSON host}, endpoint = ${builtins.toJSON endpoint} }"
  ) cfg.hosts;
in
{
  imports = [ inputs.self.homeModules.rex ];

  options.liberion.desktop.rex-desktop.hosts =
    lib.liberion.module.mkOpt'
      (lib.types.listOf (lib.types.strMatching "[a-z0-9][a-z0-9-]*"))
      [ ];

  config.programs.rex = {
    package = null;
    config = if cfg.hosts == [ ] then null else hostDeclarations + "\n";
  };
}
