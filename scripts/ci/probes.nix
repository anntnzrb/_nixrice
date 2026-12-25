{
  flake,
  name ? null,
  part ? null,
  parts ? null,
  target ? null,
}:
let
  f = builtins.getFlake flake;
  inherit (f.inputs.nixpkgs) lib;
  inherit (import "${f}/identity.nix") user;
  shardCount =
    if parts != null then parts else (lib.importJSON ./parts.json).${target};
  inherit
    (import "${f}/lib" {
      inherit lib;
      root = f;
    })
    routeHome
    ;

  probeClan = f.inputs.clan-core.lib.clan {
    self = f;
    directory = f + "/scripts/ci";
    inherit (f.clan) specialArgs pkgsForSystem;
    meta = { inherit (f.clan.inventory.meta) name domain; };
    machines.probe = {
      imports = [
        f.nixosModules.default
        (routeHome [ f.homeModules.default ])
      ];
      nixpkgs.hostPlatform = "x86_64-linux";
      users.users.${user}.isNormalUser = true;
      boot.loader.grub.enable = lib.mkDefault false;
      fileSystems."/" = lib.mapAttrs (_: lib.mkDefault) {
        device = "/dev/disk/by-label/probe";
        fsType = "ext4";
      };
      system.stateVersion = lib.mkDefault lib.trivial.release;
    };
    inventory.machines.darwin-probe.machineClass = "darwin";
    machines.darwin-probe = {
      imports = [
        f.darwinModules.default
        (routeHome [ f.homeModules.default ])
      ];
      nixpkgs.hostPlatform = "aarch64-darwin";
    };
  };
  probe = probeClan.config.nixosConfigurations.probe;
  darwinProbe = probeClan.config.darwinConfigurations.darwin-probe;

  home = sys: {
    inherit sys;
    modules = f.homeModules;
    wrap = m: routeHome [ m ];
  };
  system = sys: modules: {
    inherit sys modules;
    wrap = m: m;
  };

  targets = {
    nixos-probe = system probe f.nixosModules;
    darwin-probe = system darwinProbe f.darwinModules;
    home-probe = home probe;
    home-darwin-probe = home darwinProbe;
  };
  names =
    t:
    let
      all = lib.attrNames (removeAttrs t.modules [ "default" ]);
    in
    if part == null then
      all
    else
      lib.concatLists (
        lib.imap0 (i: n: lib.optional (lib.mod i shardCount == part) n) all
      );
  evalTarget =
    t: name:
    (t.sys.extendModules { modules = [ (t.wrap t.modules.${name}) ]; })
    .config.system.build.toplevel;
in
if target != null && name != null then
  evalTarget targets.${target} name
else if target != null then
  {
    ${target} = lib.genAttrs (names targets.${target}) (
      name: evalTarget targets.${target} name
    );
  }
else
  lib.mapAttrs (_: t: lib.genAttrs (names t) (name: evalTarget t name)) targets
