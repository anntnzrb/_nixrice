{ inputs, ... }: {
  imports = with inputs.self.darwinModules; [
    aerospace
    app-registry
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
    tern-desktop
    tinycast
    ui
  ];

  nixpkgs.hostPlatform = "aarch64-darwin";

  determinateNix.customSettings = {
    max-jobs = 5;
    cores = 4;
  };
}
