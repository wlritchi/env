# Linux user services for a machine with a Wayland session where the YubiKey
# is plugged in. Off by default. A host module turns it on:
#
#   custom.yubikey-desktop.enable = true;
#
# - Two ssh-agents (see docs/specs/2026-11-29-agent-selection-design.md): the
#   local agent, and the forwarding agent that bin/ssh/sshx forwards, whose
#   keys need a confirmation for each use. bin/ssh/wlr-ssh-add loads keys into
#   both, so that the passphrase is asked for once per login.
# - pass-fwd, which sshx forwards to the remote, so that pass on the remote
#   uses the local YubiKey (see docs/specs/2026-10-09-pass-forwarding-design.md).
# - wlr-fwd links, which point SSH_AUTH_SOCK at the agents of the machine that
#   the user is at.
# - pinentry-wayprompt for gpg-agent and pass-fwd. The pinentry that Arch
#   selects is a normal window, which niri tiles.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.yubikey-desktop;
  wlrFwd = "${config.home.homeDirectory}/.wlrenv/bin/ssh/wlr-fwd";
  lifetime = lib.optionalString (cfg.sshKeyLifetime != null) " -t ${toString cfg.sshKeyLifetime}";
  pinentry = "${pkgs.wayprompt}/bin/pinentry-wayprompt";
  # ssh-agent asks with SSH_ASKPASS_PROMPT=confirm for keys added with -c, and
  # with SSH_ASKPASS_PROMPT=none to tell the user to touch the key.
  # While a confirmation is open, ssh-agent answers no other request. Each
  # ControlMaster that forwards the agent waits for an answer when it opens an
  # agent channel, so a dialog on a screen that nobody looks at would stop ssh
  # through those masters. So a confirmation without an answer is a Deny after
  # confirmTimeout seconds.
  confirm =
    if cfg.confirmTimeout == null then
      "${pkgs.wayprompt}/bin/wayprompt"
    else
      "${pkgs.coreutils}/bin/timeout ${toString cfg.confirmTimeout} ${pkgs.wayprompt}/bin/wayprompt";
  confirmNote = lib.optionalString (
    cfg.confirmTimeout != null
  ) " (Deny after ${toString cfg.confirmTimeout} s)";
  askpass = pkgs.writeShellScript "wlr-ssh-askpass" ''
    case "''${SSH_ASKPASS_PROMPT:-}" in
      confirm)
        exec ${confirm} --title "SSH key request" \
          --description "$*${confirmNote}" --button-ok Allow --button-cancel Deny >/dev/null
        ;;
      none)
        exec ${pkgs.wayprompt}/bin/wayprompt --title "SSH key request" \
          --description "$*" --button-cancel Dismiss >/dev/null
        ;;
      *)
        exec ${pkgs.wayprompt}/bin/wayprompt-ssh-askpass "$@"
        ;;
    esac
  '';
in
{
  options.custom.yubikey-desktop = {
    enable = lib.mkEnableOption "ssh-agent and YubiKey forwarding services for a Wayland desktop";

    sshKeyLifetime = lib.mkOption {
      type = lib.types.nullOr lib.types.ints.positive;
      default = null;
      example = 28800;
      description = "Maximum lifetime in seconds of keys in both ssh-agents. Null keeps keys until logout.";
    };

    confirmTimeout = lib.mkOption {
      type = lib.types.nullOr lib.types.ints.positive;
      default = 60;
      description = "Seconds until a key confirmation of the forwarding agent without an answer is a Deny. Null waits without a limit.";
    };
  };

  config = lib.mkIf cfg.enable {
    # The commit hook (lib/git-ssh-sign.py) runs wayprompt from PATH.
    home.packages = [ pkgs.wayprompt ];

    services.ssh-agent = {
      enable = true;
      defaultMaximumIdentityLifetime = cfg.sshKeyLifetime;
    };

    # environment.d sets these for the graphical session and services only.
    # SSH_AUTH_SOCK is a wlr-fwd link, so that it follows the machine that the
    # user is at. Do not set SSH_AUTH_SOCK in env.bash: an ssh session on this
    # machine must keep the agent that sshd forwards.
    systemd.user.sessionVariables = {
      SSH_AUTH_SOCK = "\${XDG_RUNTIME_DIR}/wlr-fwd/ssh-agent.sock";
      SSH_ASKPASS = "${askpass}";
    };

    # Not services.gpg-agent: it adds its own socket units, which would replace
    # the distro units. pass-fwd connects to the extra socket of the distro units.
    # gpg-agent reads this file only when it starts or reloads. Without a reload,
    # it keeps the old pinentry path, which a garbage collection can remove.
    home.file.".gnupg/gpg-agent.conf" = {
      text = ''
        pinentry-program ${pinentry}
      '';
      onChange = "${pkgs.gnupg}/bin/gpgconf --reload gpg-agent";
    };

    # The confirmation dialogs need the Wayland session.
    systemd.user.services.ssh-agent-fwd = {
      Unit = {
        Description = "SSH agent that sshx forwards, with a confirmation for each use of a key";
        Documentation = "file://%h/.wlrenv/docs/specs/2026-11-29-agent-selection-design.md";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStart = "${lib.getExe' config.services.ssh-agent.package "ssh-agent"} -D -a %t/ssh-agent-fwd${lifetime}";
        Environment = [
          "SSH_ASKPASS=${askpass}"
          "SSH_ASKPASS_REQUIRE=force"
        ];
        SuccessExitStatus = 2;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };

    # Services use SSH_AUTH_SOCK before any tmux client or sshx session selects
    # a machine, so make the links at login.
    systemd.user.services.wlr-fwd = {
      Unit.Description = "Make the wlr-fwd agent links";
      Service = {
        Type = "oneshot";
        ExecStart = "${wlrFwd} ensure";
        RemainAfterExit = true;
      };
      Install.WantedBy = [ "default.target" ];
    };

    systemd.user.services.pass-fwd = {
      Unit = {
        Description = "Verifying proxy for gpg-agent requests forwarded by sshx";
        Documentation = "file://%h/.wlrenv/docs/specs/2026-10-09-pass-forwarding-design.md";
        # The confirm dialogs need the Wayland session.
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStart = "%h/.local/bin/wlr-pass-fwd serve --pinentry ${pinentry}";
        Restart = "on-failure";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
  };
}
