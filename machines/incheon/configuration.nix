{ inputs, ... }: {
  imports = [ inputs.self.darwinModules.rex ];

  nixpkgs.hostPlatform = "aarch64-darwin";

  determinateNix.customSettings = {
    max-jobs = 8;
    cores = 4;
  };
}
