# A local Hyperspace server (https://github.com/wlritchi/hyperspace) as a user
# service: systemd on Linux, launchd on macOS. It is for a workstation that
# keeps its sessions to itself; a fleet of hosts shares one server that runs
# elsewhere (see docs/deploy.md in the hyperspace repository). Off by
# default. A host module or the private overlay turns it on:
#
#   custom.hyperspace-server.enable = true;
#
# At its first start, the service makes a workstation credential for this host
# and writes the token to tokenFile. The client does not find this server by
# itself: its config.toml (a private overlay dotfile) needs
#
#   url = "http://127.0.0.1:8139"
#   token_file = "~/.config/hyperspace/local-token"
#
# The client accepts plain HTTP only to a loopback address, so keep the server
# on loopback.
#
# Transcript search is semantic (hybrid) by default. At its first search, the
# server downloads the embedding model from Hugging Face into dataDir/models,
# unless localModelDir gives it a directory of the model files. Set
# HYPERSPACE_EMBEDDER = "none" in `environment` for text search only.
# After the upgrade to a server with search, run `hyperspace backfill-search`
# once to index the existing sessions.
{
  config,
  lib,
  pkgs,
  hostname,
  hyperspace,
  ...
}:

let
  cfg = config.custom.hyperspace-server;

  start = pkgs.writeShellApplication {
    name = "hyperspace-server-start";
    runtimeInputs = [
      cfg.package
      pkgs.coreutils
    ];
    text = builtins.readFile ./hyperspace-server-start.bash;
  };

  environment = {
    HYPERSPACE_LISTEN_HOST = cfg.host;
    HYPERSPACE_PORT = toString cfg.port;
    HYPERSPACE_DATA_DIR = cfg.dataDir;
  }
  // lib.optionalAttrs (cfg.tokenFile != null) {
    WLR_HYPERSPACE_CLIENT_HOST = cfg.clientHost;
    WLR_HYPERSPACE_TOKEN_FILE = cfg.tokenFile;
  }
  // lib.optionalAttrs (cfg.wakeTokenFile != null) {
    WLR_HYPERSPACE_WAKE_TOKEN_FILE = cfg.wakeTokenFile;
  }
  // lib.optionalAttrs (cfg.localModelDir != null) {
    # Interpolation, not toString: a Nix path goes into the store, and the
    # unit then keeps a package (or that store copy) from garbage collection.
    HYPERSPACE_LOCAL_MODEL_DIR = "${cfg.localModelDir}";
  }
  // cfg.environment;

  logFile = "${config.home.homeDirectory}/Library/Logs/hyperspace-server.log";
in
{
  options.custom.hyperspace-server = {
    enable = lib.mkEnableOption "a local Hyperspace server for the sessions of this workstation";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.callPackage ./pkgs/hyperspace-server.nix { src = hyperspace; };
      defaultText = lib.literalExpression "the release pinned by the `hyperspace` flake input";
      description = "Hyperspace server package.";
    };

    host = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = ''
        HTTP bind address. The client refuses plain HTTP to an address that
        is not loopback, so another address needs a TLS proxy in front.
      '';
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8139;
      description = "HTTP port.";
    };

    dataDir = lib.mkOption {
      type = lib.types.str;
      default = "${config.xdg.dataHome}/hyperspace";
      defaultText = lib.literalExpression ''"''${config.xdg.dataHome}/hyperspace"'';
      description = ''
        Where the server keeps the transcripts, its index, accounts.toml, the
        search index (search.sqlite3), and the embedding model (models/).
        Back it up: it is the only copy of the backed-up sessions.
      '';
    };

    clientHost = lib.mkOption {
      type = lib.types.str;
      default = lib.toLower (lib.head (lib.splitString "." hostname));
      defaultText = lib.literalExpression "the short host name, in lowercase";
      description = ''
        The host name of the credential in tokenFile. Use the client's `host`
        setting (default: the short system host name in lowercase).
      '';
    };

    tokenFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = "${config.xdg.configHome}/hyperspace/local-token";
      defaultText = lib.literalExpression ''"''${config.xdg.configHome}/hyperspace/local-token"'';
      description = ''
        If this file does not exist when the server starts, the service makes
        a workstation credential (scopes append, read, grant; read all) for
        clientHost and writes its token here. Point the client's `token_file`
        at it. To make a new credential, revoke the old one with
        `hyperspace-revoke-credential`, delete the file, and restart the
        service. null makes no credential; then use `hyperspace-new-credential`
        and `hyperspace login`.
      '';
    };

    wakeTokenFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = lib.literalExpression ''"''${config.xdg.dataHome}/subspace/hyperspace-wake-key"'';
      description = ''
        If this is set and the file does not exist when the server starts,
        the service makes a credential for subspace wakes (scopes wake,
        reopen) and writes its token here. Name the file as the `key_file`
        of a webhook in the subspace accounts file, with the URL
        http://127.0.0.1:<port>/v1/wake/{harness}. Subspace puts the
        session's harness (claude-code, codex or agy) in place of
        {harness}. A message to a stopped session then makes the launcher
        (custom.hyperspace-launcher) resume it.
      '';
    };

    localModelDir = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      example = lib.literalExpression "config.custom.hyperspace-server.package.embeddingModel";
      description = ''
        A directory with the files of the embedding model
        (HYPERSPACE_LOCAL_MODEL_DIR). The server loads the model from it and
        never downloads. The files must match the SHA-256 pins of the server.
        If they do not, semantic search stays off and the server logs the bad
        file.

        `package.embeddingModel` gets the pinned files into the Nix store. A
        string such as "/srv/models/granite" names a directory outside the
        store; the deploy doc of the hyperspace repository tells how to get
        the files with `hf download`. A Nix path (not a string) is copied
        into the store.
      '';
    };

    environment = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      example = {
        HYPERSPACE_SLOW_REQUEST_SECONDS = "2";
      };
      description = ''
        Other server settings (see "Configuration" in docs/specs/ in the
        hyperspace repository).
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    # For the admin scripts (hyperspace-new-credential and others), set
    # HYPERSPACE_DATA_DIR if dataDir is not the default.
    home.packages = [ cfg.package ];

    systemd.user.services.hyperspace-server = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Unit = {
        Description = "Hyperspace server for the sessions of this workstation";
        Documentation = "https://github.com/wlritchi/hyperspace/blob/main/docs/deploy.md";
      };
      Service = {
        Type = "simple";
        ExecStart = lib.getExe start;
        Environment = lib.mapAttrsToList (name: value: "${name}=${value}") environment;
        UMask = "0077";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };

    launchd.agents.hyperspace-server = lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
      enable = true;
      config = {
        ProgramArguments = [ (lib.getExe start) ];
        EnvironmentVariables = environment;
        Umask = 63;
        RunAtLoad = true;
        KeepAlive = true;
        ProcessType = "Background";
        ThrottleInterval = 5;
        StandardOutPath = logFile;
        StandardErrorPath = logFile;
      };
    };
  };
}
