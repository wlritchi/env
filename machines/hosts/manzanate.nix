{ pkgs, ... }:

{
  home.packages = [ (pkgs.callPackage ../pkgs/codex-voice.nix { }) ];

  custom.librewolf.enable = true;
  custom.yubikey-desktop.enable = true;

  programs.browserpass = {
    enable = true;
    browsers = [ "librewolf" ];
  };
}
