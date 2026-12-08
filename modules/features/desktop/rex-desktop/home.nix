{ inputs, ... }: {
  imports = [ inputs.self.homeModules.rex ];

  programs.rex.package = null;
}
