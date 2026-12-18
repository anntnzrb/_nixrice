{ lib, pkgs, ... }: {
  services.envfs = {
    enable = true;
    extraFallbackPathCommands = "ln -sf ${lib.getExe pkgs.bashInteractive} $out/bash";
  };

  environment.systemPackages = with pkgs; [
    dash
    gcc
    libxml2
    psmisc
  ];
}
