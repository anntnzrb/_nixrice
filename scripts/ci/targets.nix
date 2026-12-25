{
  all ? false,
  flake,
}:
let
  f = if builtins.isAttrs flake then flake else builtins.getFlake flake;
  inherit (f.inputs.nixpkgs) lib;
  inherit
    (import "${f}/lib" {
      inherit lib;
      root = "${f}";
    })
    isArchived
    ;
  inherit (import "${f}/identity.nix") user;
  target = name: attr: drv: {
    inherit name attr;
    inherit (drv) system drvPath;
    out = drv.outPath;
  };
  # CI builds and caches the live set; `all` is every configuration, for checks
  # that only evaluate.
  live = lib.filterAttrs (
    n: _: all || !(isArchived f.clan.inventory.machines.${n})
  );
  excludedHomes = lib.optional (!all) "${user}@wsl";
in
lib.mapAttrsToList (
  n: c:
  target n "nixosConfigurations.${n}.config.system.build.toplevel"
    c.config.system.build.toplevel
) (live f.nixosConfigurations)
++ lib.mapAttrsToList (
  n: c: target n "darwinConfigurations.${n}.system" c.system
) (live f.darwinConfigurations)
++ lib.mapAttrsToList (
  n: h:
  target n "homeConfigurations.\"${n}\".activationPackage" h.activationPackage
) (removeAttrs f.homeConfigurations excludedHomes)
++ lib.mapAttrsToList (
  s: shells: target "devshell-${s}" "devShells.${s}.default" shells.default
) f.devShells
