{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib.liberion.module) mkOpt';

  cfg = config.liberion.desktop.xsession;
in
{
  options.liberion.desktop.xsession = {
    launcher = mkOpt' (lib.types.nullOr lib.types.str) null;
  };

  config = lib.mkMerge [
    {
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
        shellAliases = {
          startx = "printf 'Do not use this command. Use the appropriate wrapper for launching the graphic environment.\n' >&2";
        };

        packages = with pkgs; [
          xclip
          arandr
          xev
          xprop
        ];
      };
    }
    (lib.mkIf (cfg.launcher != null) {
      home.shellAliases.${cfg.launcher} =
        "${lib.getExe' pkgs.xorg.xinit "startx"} ~/${config.xsession.scriptPath}";
    })
  ];
}
