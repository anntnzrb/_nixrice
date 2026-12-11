{ lib, pkgs }:
lib.liberion.pythonScript pkgs {
  name = "vendored-update";
  script = ./update.py;
  runtimeInputs = with pkgs; [
    git
    openssh
  ];
}
