# Runs `wlr-git-fastforward` every hour: a systemd user timer on Linux, a
# launchd agent on macOS. It fast-forwards the remote-tracking branches, the
# local branches, and the clean worktrees of the repositories in
# maintenance.repo, except the repositories of wlr-update.
# See docs/specs/2026-12-21-git-fastforward-design.md.
#
# On by default. To turn it off on a host:
#
#   custom.git-fastforward.enable = false;
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.git-fastforward;

  # No Nix store path, so a garbage collection cannot break the unit.
  service = "${config.home.homeDirectory}/.wlrenv/bin/meta/wlr-git-fastforward-service";
  logFile = "${config.home.homeDirectory}/Library/Logs/wlr-git-fastforward.log";
in
{
  options.custom.git-fastforward = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Whether to run `wlr-git-fastforward` every hour.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.user.services.wlr-git-fastforward = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Unit.Description = "Fast-forward git repositories in maintenance.repo";
      Service = {
        Type = "oneshot";
        ExecStart = service;
        Nice = 10;
      };
    };

    systemd.user.timers.wlr-git-fastforward = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Unit.Description = "Fast-forward git repositories every hour";
      Timer = {
        OnCalendar = "hourly";
        # Run a start that a suspend or a shutdown missed.
        Persistent = true;
        RandomizedDelaySec = "10min";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    launchd.agents.wlr-git-fastforward = lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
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
