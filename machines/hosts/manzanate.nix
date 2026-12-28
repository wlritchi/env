{ ... }:

{
  custom.bluetooth-autoconnect.enable = true;
  custom.librewolf.enable = true;
  custom.voice-call-watch.enable = true;
  custom.yubikey-desktop.enable = true;
  # Agents on this host reboot it and continue after the boot.
  custom.hyperspace-launcher.resumeHeld = true;

  programs.browserpass = {
    enable = true;
    browsers = [ "librewolf" ];
  };
}
