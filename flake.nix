{
  description = "home-manager config";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/release-26.11";
    ccpatch = {
      url = "github:wlritchi/ccpatch";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-homebrew.url = "github:zhaofengli/nix-homebrew";
    homebrew-cask = {
      url = "github:homebrew/homebrew-cask";
      flake = false;
    };
    homebrew-core = {
      url = "github:homebrew/homebrew-core";
      flake = false;
    };
    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    krew2nix = {
      url = "github:wlritchi/krew2nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # A server release tag (X.Y.Z; the client and protocol tags have
    # prefixes): `nix flake update` alone keeps the tag, so wlr-update-locks
    # moves it to the newest release first.
    hyperspace = {
      url = "github:wlritchi/hyperspace/0.52.1";
      flake = false;
    };
    nix-darwin = {
      url = "github:nix-darwin/nix-darwin/nix-darwin-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # A release tag: `nix flake update` alone keeps the tag, so
    # wlr-update-locks moves it to the newest release first.
    subspace = {
      url = "github:wlritchi/subspace/1.14.0";
      flake = false;
    };
    # Plugin releases are independent of the server. Codex and agy both
    # install from this checkout, including on hosts without a local server.
    subspace-plugin = {
      url = "github:wlritchi/subspace/plugin-v2.5.1";
      flake = false;
    };
    try = {
      url = "github:tobi/try";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # A maintained fork that builds with current zig; nixpkgs removed
    # wayprompt. Mirror: git+https://git.wlritchi.com/wlritchi/wayprompt
    # (its build.zig.zon then also needs the zig-fcft mirror). Pinned to a
    # rev because it provides the pinentry and askpass: review the upstream
    # diff before you move it.
    wayprompt = {
      url = "git+https://git.mzte.de/LordMZTE/wayprompt?rev=dec4e9227b5891c30a1e695edd2ac81f844ba154";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };
  outputs =
    {
      ccpatch,
      homebrew-cask,
      homebrew-core,
      home-manager,
      hyperspace,
      krew2nix,
      nixpkgs,
      nix-darwin,
      nix-homebrew,
      subspace,
      subspace-plugin,
      try,
      wayprompt,
      ...
    }:

    let
      aerospaceOverlay = final: prev: {
        aerospace = prev.aerospace.overrideAttrs (oldAttrs: rec {
          version = "0.20.2-Beta";
          src = prev.fetchzip {
            url = "https://github.com/nikitabobko/AeroSpace/releases/download/v${version}/AeroSpace-v${version}.zip";
            sha256 = "sha256-PyWHtM38XPNkkEZ0kACPia0doR46FRpmSoNdsOhU4uw=";
          };
        });
      };

      waypromptOverlay = final: prev: {
        wayprompt = wayprompt.packages.${prev.stdenv.hostPlatform.system}.default.overrideAttrs (old: {
          # Fixes the build on aarch64 (16K pages). Remove it when the
          # fork has the fix.
          patches = (old.patches or [ ]) ++ [ ./machines/pkgs/wayprompt-page-size-min.patch ];
        });
      };

      overlays = [
        aerospaceOverlay
        waypromptOverlay
      ];

      mkPkgs =
        {
          system,
          extraUnfreePredicate ? (_: false),
        }:
        import nixpkgs {
          inherit system;
          config.allowUnfreePredicate = extraUnfreePredicate;
          inherit overlays;
        };

      # Impure: resolve system, hostname, and username from environment
      system =
        let
          env = builtins.getEnv "NIX_SYSTEM";
        in
        if env != "" then env else builtins.currentSystem;
      hostname =
        let
          env = builtins.getEnv "NIX_HOSTNAME";
        in
        if env != "" then env else "default";
      username =
        let
          # Prefer SUDO_USER so that running e.g. `sudo darwin-rebuild` still
          # resolves to the invoking user. nix-homebrew refuses to run as root.
          sudoUser = builtins.getEnv "SUDO_USER";
          user = builtins.getEnv "USER";
        in
        if sudoUser != "" then
          sudoUser
        else if user != "" then
          user
        else
          "unknown";

      isDarwin = builtins.match ".*-darwin" system != null;
      platformModule = if isDarwin then ./machines/darwin.nix else ./machines/linux.nix;

      mkHomeConfiguration =
        {
          extraUnfreePredicate ? (_: false),
          extraModules ? [ ],
        }:
        home-manager.lib.homeManagerConfiguration {
          pkgs = mkPkgs {
            inherit system;
            # Always allow the ccpatch-built Claude Code (the only unfree
            # package in the base config); compose with any predicate an overlay
            # repo extends us with.
            extraUnfreePredicate =
              pkg:
              builtins.elem (nixpkgs.lib.getName pkg) [
                "claude-code-patched"
                "claude-code-stock"
              ]
              || extraUnfreePredicate pkg;
          };
          modules = [ platformModule ] ++ extraModules;
          extraSpecialArgs = {
            inherit
              ccpatch
              hostname
              hyperspace
              username
              krew2nix
              subspace
              subspace-plugin
              try
              ;
          };
        };
    in
    {
      lib = {
        inherit
          mkPkgs
          mkHomeConfiguration
          overlays
          ;
      };

      # Re-export the CLI tools from the locked inputs so wlr-nix-rebuild runs
      # the same versions declared here, with flake.lock as the single source
      # of truth.
      packages.${system} = {
        home-manager = home-manager.packages.${system}.home-manager;
      }
      // nixpkgs.lib.optionalAttrs isDarwin {
        darwin-rebuild = nix-darwin.packages.${system}.darwin-rebuild;
      };

      # Toolchain for rust-utils development and its pre-commit hooks: the
      # rustc that machines/pkgs builds the utilities with. Enter it with
      # `nix develop --impure ~/.wlrenv#rust`.
      devShells.${system}.rust =
        let
          pkgs = mkPkgs { inherit system; };
        in
        pkgs.mkShell {
          packages = with pkgs; [
            cargo
            clippy
            rust-analyzer
            rustc
            rustfmt
          ];
          RUST_SRC_PATH = pkgs.rustPlatform.rustLibSrc;
        };

      homeConfigurations.default = mkHomeConfiguration { };

      darwinConfigurations.default = nix-darwin.lib.darwinSystem {
        inherit system;
        modules = [
          nix-homebrew.darwinModules.nix-homebrew
          ./machines/darwin-system.nix
        ];
        specialArgs = {
          inherit username homebrew-cask homebrew-core;
        };
      };
    };
}
