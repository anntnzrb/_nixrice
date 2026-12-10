{
  config,
  lib,
  pkgs,
  ...
}:
let
  exe = lib.getExe config.programs.direnv.package;
in
{
  imports = [
    (lib.liberion.zshIntegration {
      inherit pkgs;
      program = "direnv";
      command = "${exe} hook zsh";
    })
  ];

  programs.direnv = {
    enable = true;
    silent = true;
    nix-direnv.enable = true;
    config.global = {
      load_dotenv = true;
      strict_env = true;
      hide_env_diff = true;
    };
  };

  home.shellAliases.dirrr = "${exe} allow && ${exe} reload";
}
