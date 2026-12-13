{ inputs, lib, ... }: {
  imports = [
    (lib.liberion.routeHome [ (inputs.self + "/modules/base/core/home.nix") ])
  ];

  nixpkgs.hostPlatform = "aarch64-darwin";

  determinateNix.customSettings = {
    max-jobs = 8;
    cores = 4;
  };
}
