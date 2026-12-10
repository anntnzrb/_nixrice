{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib.liberion.module) mkOpt';
  inherit (lib.types)
    str
    listOf
    attrsOf
    enum
    ;
  inherit (config.liberion.core) keyboard;

  cfg = config.liberion.desktop.wm.sway;
  bemenuRun = lib.getExe' pkgs.bemenu "bemenu-run";
  sway = lib.getExe config.wayland.windowManager.sway.package;
  waybar = lib.getExe config.programs.waybar.package;
in

{
  imports = [
    inputs.self.homeModules.session
    ./waybar.nix
  ];

  options.liberion.desktop.wm.sway = {
    autoStart = mkOpt' (listOf str) [ ];

    modifier = mkOpt' (enum [
      "Mod1"
      "Mod4"
    ]) "Mod4";

    output = mkOpt' (attrsOf (attrsOf str)) { };
  };

  config = {
    home = {
      shellAliases = {
        sway = "printf 'Do not use this command. To launch sway use the 'wm-exec-sway' wrapper.\n' >&2";
        wm-exec-sway = "${sway}";
      };

      packages = [ pkgs.iosevka-comfy.comfy ];
    };

    wayland.windowManager.sway = {
      enable = true;
      xwayland = true;

      wrapperFeatures = {
        gtk = true;
      };

      config =
        let
          fonts = {
            names = [ "Iosevka Comfy Motion" ];
            style = "SemiLight Italic";
            size = 11.0;
          };
        in
        {
          inherit (cfg) output modifier;
          inherit fonts;

          up = "k";
          down = "j";
          right = "l";
          left = "h";

          startup = map (cmd: { command = cmd; }) cfg.autoStart;

          colors = {
            background = "#1C1B19";

            focused = {
              background = "#3A3A3A";
              border = "#918175";
              childBorder = "#918175";
              indicator = "#FBB829";
              text = "#FBB829";
            };

            unfocused = {
              background = "#262626";
              border = "#262626";
              childBorder = "#262626";
              indicator = "#262626";
              text = "#918175";
            };

            focusedInactive = {
              background = "#3A3A3A";
              border = "#3A3A3A";
              childBorder = "#3A3A3A";
              indicator = "#3A3A3A";
              text = "#918175";
            };

            placeholder = {
              background = "#121212";
              border = "#3A3A3A";
              childBorder = "#3A3A3A";
              indicator = "#3A3A3A";
              text = "#918175";
            };

            urgent = {
              background = "#262626";
              border = "#EF2F27";
              childBorder = "#EF2F27";
              indicator = "#EF2F27";
              text = "#EF2F27";
            };
          };

          window = {
            titlebar = true;
            border = 3;
          };

          bars = [
            {
              inherit fonts;

              command = waybar;
              position = "top";
              trayOutput = "*";

              colors =
                let
                  background = "#1C1B19";
                in
                {
                  inherit background;
                  focusedBackground = background;

                  activeWorkspace = {
                    background = "#3A3A3A";
                    border = "#3A3A3A";
                    text = "#918175";
                  };

                  focusedWorkspace = {
                    background = "#3A3A3A";
                    border = "#918175";
                    text = "#FBB829";
                  };

                  inactiveWorkspace = {
                    background = "#262626";
                    border = "#3A3A3A";
                    text = "#918175";
                  };

                  urgentWorkspace = {
                    background = "#E02C6D";
                    border = "#E02C6D";
                    text = "#FCE8C3";
                  };
                };
            }
          ];

          keybindings =
            let
              mod = cfg.modifier;
              modShift = "${mod}+Shift";
              modAlt = "${mod}+Alt";
            in
            {
              "${mod}+Return" =
                "exec ${lib.getExe config.liberion.desktop.session.apps.terminal}";
              "${mod}+d" = "exec ${bemenuRun}";

              "${modShift}+q" = "kill";
              "${modAlt}+r" = "reload";
              "${modAlt}+q" = "exit";

              "${modShift}+space" = "floating toggle";
              "${modShift}+f" = "fullscreen toggle";
            }
            //
              lib.concatMapAttrs
                (key: dir: {
                  "${mod}+${key}" = "focus ${dir}";
                  "${modShift}+${key}" = "move ${dir}";
                })
                {
                  h = "left";
                  j = "down";
                  k = "up";
                  l = "right";
                  Left = "left";
                  Down = "down";
                  Up = "up";
                  Right = "right";
                }
            // (
              lib.liberion.wm.forWorkspaces (
                { verb, ws, ... }:
                if verb == "focus" then
                  {
                    name = "${mod}+${ws}";
                    value = "workspace number ${ws}";
                  }
                else
                  {
                    name = "${modShift}+${ws}";
                    value = "move container to workspace number ${ws}";
                  }
              )
              |> lib.listToAttrs
            );

          gaps = {
            inner = 10;
          };

          input = {
            "*" = {
              xkb_layout = keyboard.layout;
              xkb_variant = keyboard.variant;
              repeat_delay = toString keyboard.autoRepeatDelay;
              repeat_rate = toString keyboard.autoRepeatInterval;

              accel_profile = "flat";
              drag = "true";
              dwt = "true";
              natural_scroll = "false";
              scroll_method = "two_finger";
              tap = "true";
            };
          };

          seat = {
            "*" = {
              hide_cursor = "2000";
            };
          };

          menu = "";
          terminal = "";
          modes = { };
          workspaceLayout = "default";
          workspaceAutoBackAndForth = false;
        };
    };
  };
}
