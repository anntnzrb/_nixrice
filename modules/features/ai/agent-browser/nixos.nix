{ pkgs, ... }: {
  environment.systemPackages = [ pkgs.xvfb ];

  fonts.packages = with pkgs; [
    liberation_ttf
    noto-fonts-color-emoji
  ];
}
