{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib.liberion.module) mkOpt';

  cfg = config.liberion.desktop.xsession;

  launch = "${lib.getExe' pkgs.xorg.xinit "startx"} ~/${config.xsession.scriptPath}";
in
{
  options.liberion.desktop.xsession = {
    launchers = mkOpt' (lib.types.listOf lib.types.str) [ ];
  };

  config = {
    xsession = {
      enable = true;
      profilePath = ".config/xorg/xprofile-hm";
      scriptPath = ".config/xorg/xsession-hm";

      initExtra = with config.liberion.core.keyboard; ''
        ${lib.getExe pkgs.xset} r rate ${toString autoRepeatDelay} ${toString autoRepeatInterval}
      '';
    };

    home = {
      sessionVariables = {
        XAUTHORITY = "${config.xdg.stateHome}/.Xauthority";
      };
      shellAliases = lib.genAttrs cfg.launchers (_: launch) // {
        startx = "printf 'Do not use this command. Use the appropriate wrapper for launching the graphic environment.\n' >&2";
      };

      packages = with pkgs; [
        xclip
        arandr
        xev
        xprop
      ];
    };
  };
}
