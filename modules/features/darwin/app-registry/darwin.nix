{
  config,
  lib,
  pkgs,
  ...
}:
let
  asUser = lib.liberion.darwin.asUser config.system.primaryUser;
  cleanup = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "app-registry-cleanup";
      script = ./cleanup.py;
      runtimeEnv = {
        LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister";
      };
    }
  );
in
{
  system.activationScripts.postActivation.text = lib.mkAfter ''
    ${asUser} ${cleanup} || echo >&2 "app-registry: cleanup incomplete, retrying next switch"
  '';
}
