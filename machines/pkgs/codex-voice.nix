{
  cmake,
  fetchFromGitHub,
  fetchurl,
  lib,
  pipewire,
  python3,
  stdenv,
  writeShellApplication,
}:

let
  transcribe = stdenv.mkDerivation (finalAttrs: {
    pname = "transcribe-cpp";
    version = "0.6.0";
    src = fetchFromGitHub {
      owner = "handy-computer";
      repo = "transcribe.cpp";
      tag = "v${finalAttrs.version}";
      hash = "sha256-ExSBAUURQoSt5wpiyPzTqJWJgsoa3u36v8/FHhbw3nY=";
    };
    nativeBuildInputs = [ cmake ];
    cmakeFlags = [
      "-DTRANSCRIBE_BUILD_TESTS=OFF"
      "-DGGML_NATIVE=OFF"
    ];
    buildFlags = [ "transcribe-cli" ];
    installPhase = ''
      runHook preInstall
      install -Dm755 bin/transcribe-cli "$out/bin/transcribe-cli"
      runHook postInstall
    '';
  });
  model = fetchurl {
    url = "https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11/cohere-transcribe-2.0-nano-Q8_0.gguf";
    hash = "sha256-KvsWvOA+dfLCWu/D28Dquoc0qYpt2zu6UBR9a2/LzYk=";
  };
in
writeShellApplication {
  name = "wlr-codex-voice";
  text = ''
    exec ${python3}/bin/python3 ${../../src/wlrenv/codex_voice.py} \
      ${lib.getExe' pipewire "pw-record"} ${transcribe}/bin/transcribe-cli ${model} "$@"
  '';
}
