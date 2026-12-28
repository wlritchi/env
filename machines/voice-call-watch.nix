{
  config,
  pkgs,
  lib,
  ...
}:

let
  cfg = config.custom.voice-call-watch;
  sounds = "${pkgs.sound-theme-freedesktop}/share/sounds/freedesktop/stereo";
in
{
  options.custom.voice-call-watch.enable = lib.mkEnableOption "sounds before and after a silent Claude Code voice call ends";

  config = lib.mkIf cfg.enable {
    systemd.user.services.voice-call-watch = {
      Unit = {
        Description = "Warn before a silent Claude Code voice call ends";
        After = [ "pipewire.service" ];
      };
      Service = {
        Type = "exec";
        ExecStart = lib.concatStringsSep " " [
          "${pkgs.python3}/bin/python3 ${../src/wlrenv/voice_call_watch.py}"
          "--warning-sound ${sounds}/message.oga"
          "--ended-sound ${sounds}/service-logout.oga"
        ];
        Restart = "on-failure";
        RestartSec = 10;
      };
      Install = {
        WantedBy = [ "default.target" ];
      };
    };
  };
}
