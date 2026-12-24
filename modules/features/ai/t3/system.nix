{ inputs, ... }@args:
{
  imports = [
    inputs.self."${args._class}Modules".tailscale
    (inputs.self + "/modules/features/ai/cliproxyapi/management-key.nix")
  ];

  liberion.network.tailscale.expose.t3 = {
    port = 8443;
    target = "http://127.0.0.1:3773";
  };
}
