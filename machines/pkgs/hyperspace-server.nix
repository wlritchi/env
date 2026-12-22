# Hyperspace server: the transcript store and session teleport server that
# the hyperspace client and plugin talk to (https://github.com/wlritchi/hyperspace).
#
# `src` is the `hyperspace` flake input, pinned to a release tag in flake.nix.
# Upstream runs the server as a PEP 723 uv script. Here its few dependencies
# come from nixpkgs instead of the uv lock, so the service never resolves
# packages at start. The server and the admin scripts import ../lib by a path
# relative to themselves, so the tree keeps the upstream layout. When upstream
# adds a dependency to the PEP 723 header of server/hyperspace-server.py, add
# it to `python` below. installCheckPhase fails the build if a lib module
# cannot import.
# hyperspace-protocol is pure Python with no install-time steps (its version
# comes from git tags, which a source tarball does not have), so it goes on
# PYTHONPATH instead of being built.
{
  lib,
  stdenvNoCC,
  callPackage,
  fetchFromGitHub,
  python3,
  makeWrapper,
  src,
}:

let
  python = python3.withPackages (ps: [
    ps.numpy
    ps.prometheus-client
    ps.starlette
    ps.uvicorn
    ps.zstandard
    (fastembed ps)
  ]);

  # Semantic search uses fastembed. The default model
  # (granite-embedding-small-english-r2) needs fastembed 0.10 or later, and
  # nixpkgs has an older version.
  fastembed =
    ps:
    ps.fastembed.overridePythonAttrs (old: rec {
      version = "0.10.0";
      src = fetchFromGitHub {
        owner = "qdrant";
        repo = "fastembed";
        tag = "v${version}";
        hash = "sha256-kOXfh/+Zt+cQne7ZF/pNxgxqxZBRuWXvmioCSl5TFg8=";
      };
      # 0.10 builds with uv_build and pins one minor version of it. nixpkgs
      # has a different version, so postPatch removes the pin.
      build-system = [ ps.uv-build ];
      postPatch = (old.postPatch or "") + ''
        substituteInPlace pyproject.toml \
          --replace-fail '"uv_build>=0.13.0,<0.14.0"' '"uv_build"'
      '';
      dependencies = lib.filter (
        p:
        !(lib.elem (p.pname or "") [
          "pystemmer"
          "snowballstemmer"
        ])
      ) old.dependencies;
      # nixpkgs marks aarch64-linux as a bad platform because onnxruntime
      # aborts in the import check. This override skips the check there and
      # removes the mark: outside the build sandbox, onnxruntime works.
      pythonImportsCheck = lib.optionals (
        !python3.stdenv.hostPlatform.isAarch64 || !python3.stdenv.hostPlatform.isLinux
      ) old.pythonImportsCheck;
      meta = old.meta // {
        badPlatforms = [ ];
      };
    });
in
stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "hyperspace-server";
  version = src.shortRev or "dirty";

  inherit src;

  nativeBuildInputs = [ makeWrapper ];

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    share="$out/share/hyperspace"
    mkdir -p "$share"
    cp -r lib protocol scripts server "$share/"

    wrap() {
      makeWrapper "${python}/bin/python" "$out/bin/$1" \
        --add-flags "$share/$2" \
        --prefix PYTHONPATH : "$share/protocol/src" \
        --set PYTHONUNBUFFERED 1
    }
    wrap hyperspace-server server/hyperspace-server.py
    wrap hyperspace-new-credential scripts/new-credential.py
    wrap hyperspace-revoke-credential scripts/revoke-credential.py
    wrap hyperspace-purge scripts/purge.py
    wrap hyperspace-recheck-conflict scripts/recheck-conflict.py
    wrap hyperspace-stats scripts/stats.py

    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck

    share="$out/share/hyperspace"
    for module in "$share"/lib/*.py; do
      name=$(basename "$module" .py)
      PYTHONPATH="$share/lib:$share/protocol/src" "${python}/bin/python" -c "import $name" \
        || { echo "cannot import lib/$name.py: add its dependency to python" >&2; exit 1; }
    done

    runHook postInstallCheck
  '';

  passthru = {
    inherit python;
    # The files of the default embedding model, for localModelDir in
    # machines/hyperspace-server.nix.
    embeddingModel = callPackage ./hyperspace-embedding-model.nix {
      server = finalAttrs.finalPackage;
    };
  };

  meta = {
    description = "Append-only backup store for coding-agent transcripts, with session teleport";
    homepage = "https://github.com/wlritchi/hyperspace";
    mainProgram = "hyperspace-server";
    platforms = lib.platforms.unix;
  };
})
