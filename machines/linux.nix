{
  config,
  pkgs,
  lib,
  hostname ? "default",
  username ? "wlritchi",
  ...
}:

let
  hostModule = ./hosts + "/${hostname}.nix";
  hostImports = lib.optional (builtins.pathExists hostModule) hostModule;
in
{
  imports = [
    ./common.nix
    ./systemd-services.nix
    ./librewolf-extension.nix
    ./niri-spacer.nix
    ./bluetooth-autoconnect.nix
    ./voice-call-watch.nix
    ./yubikey-desktop.nix
  ]
  ++ hostImports;

  custom.krewPlugins = [
    "modify-secret"
    "rabbitmq"
    "rook-ceph"
  ];

  home.packages = with pkgs; [
    (callPackage ./pkgs/codex-voice.nix { })
    (writeShellApplication {
      name = "wlr-codex-input";
      text = ''
        exec ${python3}/bin/python3 ${../src/wlrenv/codex_voice.py} --keyboard-only "$@"
      '';
    })
    cargo-llvm-cov # broken on Darwin; only used for niri-spacer coverage (Linux-only)
    mold-unwrapped # not `mold`: the bintools wrapper propagates glibc-bin, shadowing Arch's locale/localedef
    rclone
  ];

  home.username = username;
  home.homeDirectory = "/home/${username}";
  home.stateVersion = "25.11";
}
