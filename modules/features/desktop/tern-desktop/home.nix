{
  config,
  inputs,
  lib,
  osConfig,
  pkgs,
  ...
}:
let
  hosts =
    inputs.self.clan.inventory.machines
    |> lib.filterAttrs (_: machine: builtins.elem "headless" (machine.tags or [ ]))
    |> (machines: lib.liberion.fleetMembers machines [ "archived" ]);
  fleet = lib.getExe (
    lib.liberion.pythonScript pkgs {
      name = "tern-fleet";
      script = ./fleet.py;
      runtimeEnv = {
        TERN = "/Applications/Tern.app/Contents/MacOS/tern";
        TERN_DOMAIN = osConfig.clan.core.settings.domain;
        TERN_FLEET = lib.concatStringsSep " " hosts;
        TERN_SOAK = 86400;
        TERN_TIMEOUT = 600;
      };
    }
  );
in
{
  imports = [
    (lib.liberion.userJob {
      name = "tern-fleet";
      description = "Set up Tern on headless hosts and update them once a build has soaked here";
      schedule = 3600;
      startup = 600;
      timeout = 1800;
      command = [ fleet ];
    })
    (lib.liberion.mergeSettingsJob {
      name = "tern-settings";
      description = "Apply the declared Tern settings";
      declared = import ./settings.nix;
      target = "${config.home.homeDirectory}/Library/Application Support/Tern/settings.json";
    })
  ];
}
