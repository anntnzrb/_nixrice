{ inputs, ... }: {
  imports = with inputs.self.nixosModules; [ tern ];

  services.xserver.enable = false;

  documentation.enable = false;
}
