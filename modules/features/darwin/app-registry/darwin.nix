{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.home-manager.users.${user}.xdg) stateHome;
  user = config.system.primaryUser;
  asUser = lib.liberion.darwin.asUser user;
  pending = "${stateHome}/app-registry-audit.pending";
  cleanup = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "app-registry-cleanup";
      script = ./cleanup.py;
      runtimeEnv = {
        LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister";
        TCC_DATABASE = "/Library/Application Support/com.apple.TCC/TCC.db";
        AUDIT_PENDING = pending;
      };
    }
  );
  retry = ''
    if [ -f ${lib.escapeShellArg pending} ]; then
      ${cleanup} --audit-only || echo >&2 "app-registry: privacy audit failed"
    fi
  '';
in
{
  liberion.darwin.owned.files.${pending} = { };
  home-manager.users.${user}.programs = {
    bash.initExtra = retry;
    zsh.initContent = retry;
  };

  system.activationScripts.postActivation.text = lib.mkAfter ''
    ${asUser} ${cleanup} --defer-audit || echo >&2 "app-registry: cleanup incomplete, retrying next switch"
  '';
}
