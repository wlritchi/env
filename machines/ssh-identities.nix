# The SSH identity order of this machine: the keys that ssh and git ask for, most preferred first,
# when the user is at this machine. wlr-fwd points the identity slots in ~/.ssh/wlr-fwd at them,
# and sshx sends the order to remote machines
# (see docs/specs/2026-11-29-ssh-identity-order-design.md). Empty by default. The private
# overlay sets it for each host:
#
#   custom.ssh-identities.order = [ "~/.ssh/id_usb_c" "~/.ssh/id_usb_a" ];
{
  config,
  lib,
  ...
}:

let
  cfg = config.custom.ssh-identities;
  home = config.home.homeDirectory;
  expand = path: if lib.hasPrefix "~/" path then home + lib.removePrefix "~" path else path;
in
{
  options.custom.ssh-identities = {
    order = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [
        "~/.ssh/id_usb_c"
        "~/.ssh/id_usb_a"
      ];
      description = ''
        Key paths without .pub, most preferred first. Each key needs its .pub file. The private
        key file is optional, for a key that is only in an agent. wlr-fwd uses the first four.
      '';
    };
  };

  config = lib.mkIf (cfg.order != [ ]) {
    xdg.configFile."wlrenv/ssh-identities".text = lib.concatMapStrings (
      path: expand path + "\n"
    ) cfg.order;

    # Set the slots for the new order now, not at the next selection.
    home.activation.wlrFwdIdentities = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      run ${home}/.wlrenv/bin/ssh/wlr-fwd ensure || true
    '';
  };
}
