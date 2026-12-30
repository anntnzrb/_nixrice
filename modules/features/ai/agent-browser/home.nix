{ lib, pkgs, ... }:
let
  browser =
    if pkgs.stdenv.hostPlatform.isDarwin then pkgs.google-chrome else pkgs.chromium;
in
{
  # Without this, agent-browser prefers its own Chrome download, which lacks system libraries on NixOS.
  home.file.".agent-browser/config.json".text = builtins.toJSON {
    executablePath = lib.getExe browser;
  };
}
