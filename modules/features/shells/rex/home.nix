{ inputs, pkgs, ... }: {
  imports = [ inputs.rex.homeManagerModules.default ];

  programs.rex.enable = true;
  services.rex.enable = pkgs.stdenv.hostPlatform.isLinux;
}
