# The files of the default embedding model of the Hyperspace server
# (granite-embedding-small-english-r2), for HYPERSPACE_LOCAL_MODEL_DIR
# (custom.hyperspace-server.localModelDir). The server then loads the model
# from the Nix store and never downloads it.
#
# The server loads only files whose SHA-256 it pins (PINNED_MODELS in
# lib/embedding.py of the hyperspace repository). The repository, revision and
# hashes below are a copy of those pins. The build checks the files against
# the pins of `server`, so a server release that changes them fails the
# build: then copy the new pins here.
{
  lib,
  fetchurl,
  runCommand,
  server,
}:

let
  # The name of the model in fastembed, the key of PINNED_MODELS.
  model = "ibm-granite/granite-embedding-small-english-r2";
  repo = "onnx-community/granite-embedding-small-english-r2-ONNX";
  revision = "1dc7835ba0cb9c76a3618d0bf0c427c97671b3c8";
  files = {
    "config.json" = "1a1710c20911da8c96179716bf44058e54cca6fa7952cce77be83ef05edae3ee";
    "special_tokens_map.json" = "ea97ecdbcc73713039d8d64dbb05e3689495c96657fbd9a18f5bed381be81049";
    "tokenizer.json" = "feeb83348dcb033bc6b9d2e1f7906ca9eb2d122845000c9416d894d7c2927149";
    "tokenizer_config.json" = "ce06781b38bb393db68c9e0709bddd31ef5d88f2c6fbb3fd9f369778fb85e451";
    "onnx/model.onnx" = "cddb145cd1147ec24a3908b2ca2602b98b20a3d198365cff270b7cb26c98179e";
    "onnx/model.onnx_data" = "86a3a705d4598615894d89540ea71a3d9bbdb17a315e79edcd5dfc737222834b";
  };

  fetch =
    file: sha256:
    fetchurl {
      name = lib.replaceStrings [ "/" ] [ "-" ] file;
      url = "https://huggingface.co/${repo}/resolve/${revision}/${file}";
      inherit sha256;
    };

  share = "${server}/share/hyperspace";
in
runCommand "granite-embedding-small-english-r2"
  {
    nativeBuildInputs = [ server.python ];
    passthru = { inherit model repo revision; };
    meta = {
      description = "Embedding model files for the Hyperspace server, at the revision that it pins";
      homepage = "https://huggingface.co/${repo}";
      license = lib.licenses.asl20;
    };
  }
  ''
    mkdir -p "$out/onnx"
    ${lib.concatStrings (
      lib.mapAttrsToList (file: sha256: ''
        ln -s ${fetch file sha256} "$out/${file}"
      '') files
    )}

    PYTHONPATH="${share}/lib:${share}/protocol/src" python3 - "$out" ${lib.escapeShellArg model} <<'EOF'
    import sys
    from pathlib import Path

    from embedding import PINNED_MODELS, verify_model_files

    directory, model = sys.argv[1:]
    pinned = PINNED_MODELS.get(model)
    if pinned is None:
        sys.exit(f"the server pins no files for {model}; pinned: {sorted(PINNED_MODELS)}")
    verify_model_files(Path(directory), pinned)
    EOF
  ''
