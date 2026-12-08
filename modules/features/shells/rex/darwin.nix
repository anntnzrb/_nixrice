{ inputs, lib, ... }: {
  imports = [
    (lib.liberion.routeHome [
      (inputs.self + "/modules/base/core/home.nix")
      {
        programs.rex = {
          sshGuard = false;
          terminfo = false;
        };
      }
    ])
  ];
}
