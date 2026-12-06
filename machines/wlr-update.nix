# Runs `wlr-update --auto` every hour: a systemd user timer on Linux, a launchd
# agent on macOS. The steps that need the user wait for `wlr-update`; the
# prompt and the tmux status line show `[wlr-update]` while they wait.
# See docs/specs/2026-12-06-background-updates-design.md.
#
# On by default. To turn it off on a host:
#
#   custom.wlr-update.enable = false;
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.wlr-update;

  # The service runs `home-manager switch`, which restarts units and reloads
  # agents that changed, and so would stop the service in the middle of the
  # switch. So the unit and the agent name no Nix store path, and do not
  # change when nixpkgs changes.
  service = "${config.home.homeDirectory}/.wlrenv/bin/meta/wlr-update-service";
  logFile = "${config.home.homeDirectory}/Library/Logs/wlr-update.log";
in
{
  options.custom.wlr-update = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Whether to run `wlr-update --auto` every hour.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.user.services.wlr-update = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Unit = {
        Description = "wlrenv update";
        # sd-switch: do not restart the service if the unit changes.
        X-SwitchMethod = "keep-old";
      };
      Service = {
        Type = "oneshot";
        ExecStart = service;
        Nice = 10;
      };
    };

    systemd.user.timers.wlr-update = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Unit.Description = "wlrenv update every hour";
      Timer = {
        OnCalendar = "hourly";
        # Run a start that a suspend or a shutdown missed.
        Persistent = true;
        RandomizedDelaySec = "10min";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    launchd.agents.wlr-update = lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      enable = true;
      config = {
        # The bash of macOS is 3.2; use the one of the home-manager profile.
        ProgramArguments = [
          "${config.home.profileDirectory}/bin/bash"
          service
        ];
        StartInterval = 3600;
        ProcessType = "Background";
        StandardOutPath = logFile;
        StandardErrorPath = logFile;
      };
    };
  };
}
