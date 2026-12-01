{ config, lib, ... }: {
  imports = [
    (lib.liberion.mergeSettingsJob {
      name = "paseo-desktop-sync";
      description = "Apply declared settings to the Paseo desktop configuration";
      target = "${config.home.homeDirectory}/Library/Application Support/Paseo/desktop-settings.json";
      declared = {
        settings.daemon.manageBuiltInDaemon = false;
      };
    })
  ];
}
