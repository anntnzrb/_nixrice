{ lib, pkgs, ... }:
let
  chromeForTesting = pkgs.fetchzip {
    url = "https://storage.googleapis.com/chrome-for-testing-public/159.0.8154.112/mac-arm64/chrome-mac-arm64.zip";
    hash = "sha256-mowJyFWdrJcl6BMYeaL0p46BqEGblQ4KuybnTL2Ec9Q=";
  };

  executablePath =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "${chromeForTesting}/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
    else
      lib.getExe pkgs.chromium;
in
{
  # Without this, agent-browser prefers its own Chrome download, which lacks system libraries on NixOS.
  home.file.".agent-browser/config.json".text = builtins.toJSON {
    inherit executablePath;
  };
}
