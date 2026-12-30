{ lib, pkgs, ... }:
let
  executablePath =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "${pkgs.playwright-driver.components.chromium}/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
    else
      lib.getExe pkgs.chromium;
in
{
  # Without this, agent-browser prefers its own Chrome download, which lacks system libraries on NixOS.
  home.file.".agent-browser/config.json".text = builtins.toJSON {
    inherit executablePath;
  };
}
