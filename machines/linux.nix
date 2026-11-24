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
  niri-spacer = pkgs.callPackage ./pkgs/niri-spacer.nix { };
in
{
  imports = [
    ./common.nix
    ./systemd-services.nix
    ./librewolf-extension.nix
    ./yubikey-desktop.nix
  ]
  ++ hostImports;

  custom.krewPlugins = [
    "modify-secret"
    "rabbitmq"
    "rook-ceph"
  ];

  home.packages =
    (with pkgs; [
      cargo-llvm-cov # broken on Darwin; only used for niri-spacer coverage (Linux-only)
      mold-unwrapped # not `mold`: the bintools wrapper propagates glibc-bin, shadowing Arch's locale/localedef
      rclone
    ])
    ++ [
      niri-spacer
    ];

  home.username = username;
  home.homeDirectory = "/home/${username}";
  home.stateVersion = "25.11";
}
