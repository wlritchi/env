{
  config,
  pkgs,
  lib,
  ccpatch,
  krew2nix,
  subspace-plugin,
  try,
  ...
}:

let
  ccstatusline = pkgs.callPackage ./pkgs/ccstatusline.nix { };
  entire = pkgs.callPackage ./pkgs/entire.nix { };
  delta-realpath = import ./pkgs/delta-realpath.nix { inherit pkgs; };
  git-verify-cache = pkgs.callPackage ./pkgs/git-verify-cache.nix { };
  tryPkg = try.packages.${pkgs.stdenv.hostPlatform.system}.default;
in
{
  imports = [
    ./git-fastforward.nix
    ./hyperspace-launcher.nix
    ./hyperspace-server.nix
    ./librewolf.nix
    ./llm-telemetry.nix
    ./service-env.nix
    ./ssh-identities.nix
    ./subspace-server.nix
    ./uv-tools.nix
    ./wlr-update.nix
    ccpatch.homeManagerModules.default
  ];

  options.custom.krewPlugins = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = "List of krew plugin names to install";
  };

  config = {
    custom.krewPlugins = [
      "ctx"
      "ns"
    ];

    # Workstations use Anthropic directly. The proxy service follows the flavor.
    programs.ccpatch = {
      enable = true;
      flavor = lib.mkDefault "stock";
    };

    # Codex remembers the real path of a local marketplace. Keep the root
    # stable across upgrades by linking its contents into a real directory.
    home.file.".config/wlrenv/subspace-plugin/.claude-plugin/marketplace.json".source =
      "${subspace-plugin}/.claude-plugin/marketplace.json";
    home.file.".config/wlrenv/subspace-plugin/plugin/subspace".source =
      "${subspace-plugin}/plugin/subspace";

    home.packages =
      (with pkgs; [
        bat
        bun
        cargo-audit
        cargo-deny
        csvq
        eza
        fd
        fnm
        fzf
        git
        git-lfs
        git-sync
        gnupg
        go
        jq
        k9s
        moreutils
        ncdu
        neovim
        nixfmt
        nnn
        onefetch
        prek
        qmk
        ripgrep
        rustup
        sccache
        stylua
        tmux
        uv
        watchexec
        yq-go
        zellij
        zoxide
      ])
      # Language servers for Neovim. Neovim starts the first one in PATH, so a
      # project environment (a devShell or a venv) can give its own version.
      # rust-analyzer is the rustup component (see hooks/post-upgrade), so
      # that it follows the toolchain of each project.
      ++ (with pkgs; [
        gopls
        lua-language-server
        pyright
        typescript-language-server
      ])
      ++ [
        (krew2nix.packages.${pkgs.stdenv.hostPlatform.system}.kubectl.withKrewPlugins (
          plugins: map (name: plugins.${name}) config.custom.krewPlugins
        ))
        ccstatusline
        (ccpatch.lib.mkPackages pkgs).ccpatch
        delta-realpath
        entire
        git-verify-cache
        tryPkg
      ];

    home.file.".local/bin/claude".source =
      # Claude Code's startup doctor checks this canonical native-install path.
      # Use the live profile path so version changes and garbage collection do not
      # leave a stale store symlink.
      config.lib.file.mkOutOfStoreSymlink "${config.home.profileDirectory}/bin/claude";

    programs.home-manager.enable = true;

    programs.gh = {
      enable = true;
      extensions = [ pkgs.gh-poi ];
    };

    nix = {
      package = pkgs.nix;
      settings = {
        experimental-features = [
          "nix-command"
          "flakes"
        ];
        # Optimize build parallelism
        # cores = 0 means use all available cores for each build job
        cores = 0;
        # max-jobs = auto scales with available CPU cores
        # Set to a reasonable number to avoid overwhelming the system
        max-jobs = "auto";
      };
    };
  };
}
