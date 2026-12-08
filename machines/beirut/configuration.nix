{ inputs, ... }: {
  imports = with inputs.self.darwinModules; [
    aerospace
    bash
    brave
    essentials
    firefox
    ghostty
    rex-desktop
    safari
    stremio
    t3-desktop
    tailscale
    tinycast
    ui
  ];

  nixpkgs.hostPlatform = "aarch64-darwin";

  liberion.desktop.rex-desktop.tailscale = true;

  determinateNix.customSettings = {
    max-jobs = 5;
    cores = 4;
  };
}
