{ inputs, ... }: {
  imports = with inputs.self.darwinModules; [
    aerospace
    bash
    brave
    essentials
    firefox
    ghostty
    herdr-desktop
    paseo-desktop
    safari
    stremio
    t3-desktop
    tailscale
    tinycast
    ui
  ];

  nixpkgs.hostPlatform = "aarch64-darwin";

  determinateNix.customSettings = {
    max-jobs = 5;
    cores = 4;
  };
}
