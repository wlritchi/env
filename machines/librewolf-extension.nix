{
  config,
  pkgs,
  lib,
  ...
}:

let
  # Build the LibreWolf workspace tracker extension
  librewolf-workspace-tracker = pkgs.stdenv.mkDerivation {
    pname = "librewolf-workspace-tracker";
    version = "0.1.0";

    src = ../src/librewolf-workspace-tracker;

    nativeBuildInputs = [ pkgs.zip ];

    buildPhase = ''
      # Create XPI (unsigned extension package)
      zip -r librewolf-workspace-tracker.xpi \
        manifest.json \
        background.js \
        native-messaging.js \
        restoration.js \
        icons/
    '';

    installPhase = ''
      mkdir -p $out
      cp librewolf-workspace-tracker.xpi $out/
      cp manifest.json $out/
    '';

    meta = {
      description = "Track LibreWolf windows across niri workspaces";
      homepage = "https://github.com/wlritchi/wlrenv";
    };
  };

  # Native messaging manifest
  nativeMessagingManifest = pkgs.writeTextFile {
    name = "wlr-librewolf-workspace-tracker-manifest";
    destination = "/wlr_librewolf_workspace_tracker.json";
    text = builtins.toJSON {
      name = "wlr_librewolf_workspace_tracker";
      description = "niri workspace tracking for LibreWolf";
      path = "${config.home.homeDirectory}/.local/bin/wlr-niri-librewolf-host";
      type = "stdio";
      allowed_extensions = [ "librewolf-workspace-tracker@wlrenv" ];
    };
  };

  extensionSettings = {
    "librewolf-workspace-tracker@wlrenv" = {
      installation_mode = "force_installed";
      install_url = "file://${config.home.homeDirectory}/.wlrenv/build/librewolf-workspace-tracker/librewolf-workspace-tracker.xpi";
    };
  };

  librewolf = config.programs.librewolf;

  # LibreWolf policies for automatic extension installation
  librewolfPolicies = pkgs.writeTextFile {
    name = "librewolf-policies";
    destination = "/policies.json";
    text = builtins.toJSON { inherit (librewolf) policies; };
  };

  policiesPath = "${config.home.homeDirectory}/.librewolf/policies/policies.json";

  # LibreWolf reads policies only from /etc/librewolf/policies/policies.json
  # or, if that file does not exist, from the policies.json in its install
  # directory. It does not merge the two, so the file in /etc must also
  # contain the stock policies of the distro package.
  mergePolicies = pkgs.writeShellApplication {
    name = "wlr-librewolf-merge-policies";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.jq
    ];
    text = ''
      distro=/usr/lib/librewolf/distribution/policies.json
      managed=${librewolfPolicies}/policies.json
      out=${lib.escapeShellArg policiesPath}
      etc=/etc/librewolf/policies/policies.json

      mkdir -p "$(dirname "$out")"
      tmp="$(mktemp "$out.XXXXXX")"
      if [ -r "$distro" ]; then
          jq -s '.[0] * .[1]' "$distro" "$managed" >"$tmp"
      else
          echo "warning: $distro not found; LibreWolf's stock policies are not included" >&2
          cp "$managed" "$tmp"
      fi
      chmod 644 "$tmp"
      mv -f "$tmp" "$out"

      if [ "$(readlink -f "$etc")" != "$(readlink -f "$out")" ]; then
          echo "LibreWolf does not read $out until you link it into /etc:" >&2
          echo "  sudo mkdir -p ''${etc%/*} && sudo ln -sf $out $etc" >&2
      fi
    '';
  };

in
{
  # Install the extension XPI to the wlrenv build directory
  home.file.".wlrenv/build/librewolf-workspace-tracker/librewolf-workspace-tracker.xpi".source =
    "${librewolf-workspace-tracker}/librewolf-workspace-tracker.xpi";

  # Install LibreWolf policies for automatic extension installation. When
  # programs.librewolf supplies the browser package (librewolf.nix), the
  # wrapper puts these policies in its own policies.json. A distro-packaged
  # LibreWolf reads the merged file only through a link from /etc, which the
  # activation script tells you to make. The file is regenerated on each
  # rebuild, so it does not follow a change to the stock policies until then.
  programs.librewolf.policies.ExtensionSettings = extensionSettings;
  home.activation.librewolfPolicies = lib.mkIf (!librewolf.enable || librewolf.finalPackage == null) (
    lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      run ${lib.getExe mergePolicies}
    ''
  );

  # Install native messaging manifest
  # LibreWolf looks for native messaging hosts in ~/.librewolf/native-messaging-hosts/
  home.file.".librewolf/native-messaging-hosts/wlr_librewolf_workspace_tracker.json".source =
    "${nativeMessagingManifest}/wlr_librewolf_workspace_tracker.json";
}
