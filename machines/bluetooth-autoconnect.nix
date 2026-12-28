{
  config,
  pkgs,
  lib,
  ...
}:

let
  cfg = config.custom.bluetooth-autoconnect;
in
{
  options.custom.bluetooth-autoconnect.enable = lib.mkEnableOption "connection to trusted Bluetooth headphones after a boot";

  # BlueZ reconnects only after it loses a link. If the headphones are on
  # during a boot, the host must start the connection.
  config = lib.mkIf cfg.enable {
    systemd.user.services.bluetooth-autoconnect = {
      Unit = {
        Description = "Connect to trusted Bluetooth headphones";
        # BlueZ refuses an audio connection until WirePlumber registers its
        # endpoints. This order does not wait for that, so the script retries.
        Wants = [ "wireplumber.service" ];
        After = [ "wireplumber.service" ];
      };
      Service = {
        Type = "exec";
        ExecStart = pkgs.writeShellScript "bluetooth-autoconnect" (
          builtins.readFile ./bluetooth-autoconnect.bash
        );
      };
      Install = {
        WantedBy = [ "default.target" ];
      };
    };
  };
}
