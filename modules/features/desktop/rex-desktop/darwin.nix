{ config, lib, ... }:
let
  cfg = config.liberion.desktop.rex-desktop;
  appDomain = "com.superlogical.rex";
  serverBundleId = "${appDomain}.server";
  asUser = lib.liberion.darwin.asUser config.system.primaryUser;
  rex = lib.escapeShellArg "${config.homebrew.prefix}/bin/rex";
in
{
  imports = [ (lib.liberion.darwin.homebrewApps [ "rex-app" ]) ];

  options.liberion.desktop.rex-desktop.tailscale =
    lib.mkEnableOption "Rex's built-in Tailscale";

  config = {
    liberion.darwin.owned.privacy =
      lib.liberion.darwin.ownedPrivacyGrants serverBundleId
        [
          "ScreenCapture"
          "SystemPolicyAllFiles"
        ];

    system.defaults.CustomUserPreferences.${appDomain}."rex.server.tailnet-enabled" =
      cfg.tailscale;

    system.activationScripts.postActivation.text = lib.mkAfter ''
      if [ -x ${rex} ] && ${asUser} ${rex} --autostart=false server status >/dev/null 2>&1; then
        ${asUser} ${rex} --autostart=false config reload ||
          echo >&2 "rex: could not reload the configuration"
      fi
    '';
  };
}
