{
  alsa-lib,
  autoPatchelfHook,
  fetchurl,
  lib,
  pipewire,
  python3,
  stdenv,
  writeShellApplication,
}:

let
  # nixpkgs 26.11 has Voxtype 1.1.1. Only the CPU transcriber is needed here.
  version = "1.3.2";
  release =
    {
      aarch64-linux = {
        suffix = "aarch64-cpu";
        hash = "sha256-O2Aid9ML3Kx9dK/YPMfX40+1lebaw6z1W5L+SoaL+tQ=";
      };
      x86_64-linux = {
        suffix = "x86_64-baseline";
        hash = "sha256-CCrbEnr86KDaW/yyuU/eD1fhNm6cR1pZ1cH5roOr7r8=";
      };
    }
    .${stdenv.hostPlatform.system};
  voxtype = stdenv.mkDerivation {
    pname = "voxtype";
    inherit version;
    src = fetchurl {
      url = "https://github.com/peteonrails/voxtype/releases/download/v${version}/voxtype-${version}-linux-${release.suffix}";
      inherit (release) hash;
    };
    dontUnpack = true;
    nativeBuildInputs = [ autoPatchelfHook ];
    buildInputs = [
      alsa-lib
      stdenv.cc.cc.lib
    ];
    installPhase = ''install -Dm755 "$src" "$out/bin/voxtype"'';
  };
  model = fetchurl {
    url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.en.bin";
    hash = "sha256-oDd5yG3zMjB19eeWyyzlAp8A7Ihp7uP9+4l6/jbG0AI=";
  };
in
writeShellApplication {
  name = "wlr-codex-voice";
  text = ''
    exec ${python3}/bin/python3 ${../../src/wlrenv/codex_voice.py} \
      ${lib.getExe' pipewire "pw-record"} ${voxtype}/bin/voxtype ${model} "$@"
  '';
}
