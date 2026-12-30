{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.system) primaryUser primaryUserHome;

  toWorkspace = n: appIds: lib.genAttrs appIds (_: toString n);

  wm = lib.liberion.darwin.wmHandoff {
    inherit pkgs;
    user = primaryUser;
  };
in
{
  imports = [ inputs.cajon.darwinModules.default ];

  config = {
    assertions =
      map
        (other: {
          assertion = !(config.launchd.user.agents ? ${other});
          message = "the cajon feature cannot be imported together with the ${other} feature.";
        })
        [
          "aerospace"
          "yashiki"
        ];

    liberion.darwin.owned = {
      files."${primaryUserHome}/Applications/cajon.app".recursive = true;
      privacy = lib.liberion.darwin.ownedPrivacyGrants "io.github.anntnzrb.cajon" [
        "Accessibility"
      ];
    };

    services.cajon = {
      enable = true;
      rules =
        toWorkspace 1 [
          "com.brave.Browser"
          "org.mozilla.firefox"
        ]
        // toWorkspace 2 [
          "com.mitchellh.ghostty"
          "com.raphaelamorim.rio"
          "com.superlogical.rex"
          "dev.herdr.app"
          "org.alacritty"
          "so.stencil.tern"
        ];
    };

    system.activationScripts.preActivation.text = lib.mkAfter (
      wm.stopAerospace { brewPrefix = config.homebrew.prefix; } + wm.stopYashiki
    );

    system.defaults.NSGlobalDomain.NSWindowShouldDragOnGesture = true;
  };
}
