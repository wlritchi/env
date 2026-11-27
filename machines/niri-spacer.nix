# niri-spacer, which keeps a placeholder window in the first column of each
# niri workspace. Off by default. A host module turns it on:
#
#   custom.niri-spacer.enable = true;
#
# The niri config starts niri-spacer only if it is on the PATH.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.niri-spacer;
in
{
  options.custom.niri-spacer = {
    enable = lib.mkEnableOption "the niri-spacer placeholder windows";
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ (pkgs.callPackage ./pkgs/niri-spacer.nix { }) ];
  };
}
