# The environment of systemd user services on Linux
# (docs/specs/2026-12-06-service-environment-design.md).
#
# Services get PATH from environment.d, so that a service that starts at boot
# (with linger) and one that restarts after login find the same programs.
# Nothing imports a shell environment into the user manager. niri.service
# starts through wlr-niri-exec, which adds the environment of a login shell
# for niri and the programs that it starts.
#
# To add directories (for example in the private overlay):
#
#   custom.service-env.path = [ "${config.home.homeDirectory}/.wlrenv-private/bin/foo" ];
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.custom.service-env;
  home = config.home.homeDirectory;

  # The same directories that env.bash adds for each subdirectory of bin/.
  # They point into the checkout, not the store, so a new script in an
  # existing directory needs no rebuild.
  wlrenvBinDirs = map (name: "${home}/.wlrenv/bin/${name}") (
    lib.attrNames (lib.filterAttrs (_: type: type == "directory") (builtins.readDir ../bin))
  );
in
{
  options.custom.service-env = {
    path = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      description = ''
        Directories that user services and the graphical session get in
        PATH, before the default PATH of the user manager.
      '';
    };
  };

  config = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    custom.service-env.path = [
      "${config.home.profileDirectory}/bin"
      "/nix/var/nix/profiles/default/bin"
      "${home}/.local/bin"
      "${home}/.cargo/bin"
    ]
    ++ wlrenvBinDirs;

    # The generator expands ${PATH} to the default PATH of the manager each
    # time it runs, so a daemon-reload does not add the directories again.
    # An import of PATH (systemctl --user import-environment) overrides this
    # value, so nothing in this repository imports PATH.
    systemd.user.sessionVariables.PATH = lib.concatStringsSep ":" (cfg.path ++ [ "\${PATH}" ]);

    xdg.configFile."systemd/user/niri.service.d/50-wlrenv.conf".text = ''
      [Service]
      ExecStart=
      ExecStart=${home}/.wlrenv/bin/wayland/wlr-niri-exec niri --session
    '';
  };
}
