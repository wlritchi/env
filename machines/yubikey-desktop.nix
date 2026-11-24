# Linux user services for a machine with a Wayland session where the YubiKey
# is plugged in. Off by default. A host module turns it on:
#
#   custom.yubikey-desktop.enable = true;
#
# - ssh-agent, with wayprompt for passphrase prompts. wlr-git-ssh-sign loads
#   the signing key into the agent, so that the passphrase is asked for once
#   per login.
# - pass-fwd and ssh-sk-helper, which bin/ssh/sshx forwards to the remote, so
#   that pass and git on the remote use the local YubiKey (see
#   docs/specs/2026-10-09-pass-forwarding-design.md).
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.yubikey-desktop;
in
{
  options.custom.yubikey-desktop = {
    enable = lib.mkEnableOption "ssh-agent and YubiKey forwarding services for a Wayland desktop";
  };

  config = lib.mkIf cfg.enable {
    services.ssh-agent.enable = true;

    # environment.d sets these for the graphical session only. Do not set
    # SSH_AUTH_SOCK in env.bash: in an sshx session on this machine, ssh-keygen
    # would then sign through the local agent, which ignores the forwarded
    # SSH_SK_HELPER and asks for a YubiKey on this machine.
    systemd.user.sessionVariables = {
      SSH_AUTH_SOCK = "\${XDG_RUNTIME_DIR}/${config.services.ssh-agent.socket}";
      SSH_ASKPASS = "${pkgs.wayprompt}/bin/wayprompt-ssh-askpass";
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
        ExecStart = "%h/.local/bin/wlr-pass-fwd serve";
        Restart = "on-failure";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };

    # The forward fails if the helper's protocol version differs from the
    # remote's ssh-keygen. The system helper agrees with distribution openssh.
    systemd.user.sockets.ssh-sk-helper = {
      Unit.Description = "SSH hardware secret key forwarding socket";
      Socket = {
        ListenStream = "127.0.0.1:19191";
        Accept = true;
      };
      Install.WantedBy = [ "sockets.target" ];
    };

    systemd.user.services."ssh-sk-helper@" = {
      Unit = {
        Description = "SSH hardware secret key forwarding service";
        CollectMode = "inactive-or-failed";
      };
      Service = {
        ExecStart = "/usr/lib/ssh/ssh-sk-helper";
        StandardInput = "socket";
        StandardOutput = "socket";
      };
    };
  };
}
