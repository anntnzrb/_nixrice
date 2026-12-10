{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfgOptions = lib.concatStringsSep " " config.programs.zoxide.options;
in
{
  imports = [
    (lib.liberion.zshIntegration {
      inherit pkgs;
      program = "zoxide";
      command = "${lib.getExe config.programs.zoxide.package} init zsh ${cfgOptions}";
      order = 851;
    })
  ];

  programs.zoxide.enable = true;
}
