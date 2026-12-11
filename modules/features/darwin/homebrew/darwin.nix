{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.liberion.darwin.homebrew;
  casks = {
    aerospace = "nikitabobko/tap/aerospace";
    aldente = "aldente";
    brave = "brave-browser";
    firefox = "firefox";
    ghostty = "ghostty";
    herdr-app = "herdr-app";
    obs = "obs";
    orbstack = "orbstack";
    paseo = "paseo";
    rex-app = "rex-app";
    rustdesk = "rustdesk";
    stremio = "stremio";
    t3-code = "t3-code";
    tinycast = "tinycast";
    vlc = "vlc";
    vscode = "visual-studio-code";
  };

  apps = lib.unique cfg.apps;
  pick =
    table: apps |> builtins.filter (app: table ? ${app}) |> map (app: table.${app});
  tapOf =
    cask:
    cask
    |> lib.splitString "/"
    |> lib.take 2
    |> lib.concatStringsSep "/";
  taps =
    pick casks
    |> builtins.filter (cask: lib.length (lib.splitString "/" cask) == 3)
    |> map tapOf
    |> lib.unique;

  brewPrefix = config.homebrew.prefix;
  brewRepo = "${
    config.nix-homebrew.prefixes.${brewPrefix}.library
  }/.homebrew-is-managed-by-nix";
  # Must match `brew shellenv zsh` line for line; recheck after a Homebrew upgrade.
  shellInit = ''
    export HOMEBREW_PREFIX="${brewPrefix}";
    export HOMEBREW_CELLAR="${brewPrefix}/Cellar";
    export HOMEBREW_REPOSITORY="${brewRepo}";
    [ -z "''${MANPATH-}" ] || { export MANPATH="''${MANPATH%"''${MANPATH##*[!:]}"}"; export MANPATH=":''${MANPATH#"''${MANPATH%%[!:]*}"}"; };
    export INFOPATH="${brewPrefix}/share/info:''${INFOPATH:-}";
  '';
  brewEnv = {
    HOMEBREW_NO_ANALYTICS = "1";
    HOMEBREW_NO_EMOJI = "1";
    HOMEBREW_NO_INSECURE_REDIRECT = "1";
  };
  declared =
    kind: entries:
    entries
    |> map (entry: lib.last (lib.splitString "/" entry.name))
    |> lib.sort lib.lessThan
    |> lib.concatLines
    |> pkgs.writeText "homebrew-declared-${kind}";
  maintenance = pkgs.writeShellApplication {
    name = "brew-maintenance";
    runtimeInputs = [ pkgs.coreutils ];
    runtimeEnv = brewEnv // {
      BREW = "${brewPrefix}/bin/brew";
      DECLARED_CASKS = declared "casks" config.homebrew.casks;
      DECLARED_FORMULAE = declared "formulae" config.homebrew.brews;
    };
    text = builtins.readFile ./brew-maintenance.sh;
  };
in
{
  imports = [ inputs.nix-homebrew.darwinModules.nix-homebrew ];

  options.liberion.darwin.homebrew.apps =
    lib.liberion.module.mkOpt'
      (lib.types.listOf (lib.types.enum (lib.attrNames casks)))
      [ ];

  config = {
    environment.systemPath = lib.mkOrder 1100 [
      "${brewPrefix}/bin"
      "${brewPrefix}/sbin"
    ];

    nix-homebrew = {
      enable = true;
      user = lib.liberion.identity.user;
      autoMigrate = true;
      enableBashIntegration = false;
      enableZshIntegration = false;
    };

    homebrew = {
      enable = true;
      global.autoUpdate = false;
      onActivation = {
        autoUpdate = false;
        upgrade = false;
      };

      taps = map (name: {
        inherit name;
        trusted = true;
      }) taps;
      casks = pick casks;
    };

    programs.bash.interactiveShellInit = shellInit;

    programs.zsh.interactiveShellInit = shellInit + ''
      fpath[1,0]="${brewPrefix}/share/zsh/site-functions";
      export FPATH;
    '';

    environment.variables = brewEnv;

    home-manager.users.${lib.liberion.identity.user}.liberion.maintenance.tasks.brew.command =
      [ (lib.getExe maintenance) ];
  };
}
