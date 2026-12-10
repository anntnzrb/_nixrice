{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) getExe;
  fd = getExe pkgs.fd;
in
{
  imports = [
    (lib.liberion.zshIntegration {
      inherit pkgs;
      program = "fzf";
      command = "${getExe config.programs.fzf.package} --zsh";
      order = 910;
      guard = "[[ $options[zle] = on ]]";
    })
  ];

  programs.fzf =
    let
      catCmd = "${getExe pkgs.bat} --color=auto -P";
      treeCmd = "${getExe pkgs.eza} --color=automatic --icons -T";
      defaultCommand = "${fd} --type f";
    in
    {
      enable = true;
      inherit defaultCommand;

      historyWidgetOptions = [
        "--preview 'echo {}' --preview-window down:3:hidden:wrap --bind '?:toggle-preview'"
      ];

      fileWidgetCommand = defaultCommand;
      fileWidgetOptions = [ "--preview '${catCmd} {} 2>/dev/null || ${treeCmd} {}'" ];

      changeDirWidgetCommand = "${fd} --type d";
      changeDirWidgetOptions = [ "--preview '${treeCmd} {}'" ];
    };

  home.sessionVariables = {
    FZF_COMPLETION_TRIGGER = "~~";
  };
}
