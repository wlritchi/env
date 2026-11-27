{ ... }:

{
  custom.librewolf.enable = true;
  custom.yubikey-desktop.enable = true;

  programs.browserpass = {
    enable = true;
    browsers = [ "librewolf" ];
  };
}
