{ inputs, ... }: {
  imports = with inputs.self.darwinModules; [
    agent-browser
    app-registry
    bash
    brave
    cajon
    essentials
    firefox
    ghostty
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
