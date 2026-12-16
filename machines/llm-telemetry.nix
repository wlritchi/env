# OTLP settings that send the usage events of Antigravity CLI (agy) to the
# collector of the LLM cost dashboard. agy reads OTEL settings only from these
# variables (its settings.json has no env key), so they must be in the
# environment of every process that starts agy. Shells get the same values
# from ../env; keep the two lists the same.
#
# Claude Code gets its settings from dotfiles/.claude/settings.json, and Codex
# from the [otel] table in config/codex/defaults.toml.
{
  lib,
  pkgs,
  ...
}:

let
  agyOtel = {
    ANTIGRAVITY_OTEL_ENABLED = "true";
    ANTIGRAVITY_OTEL_EXPORTER_OTLP_ENDPOINT = "https://otel.wlritchi.com";
    ANTIGRAVITY_OTEL_EXPORTER_OTLP_PROTOCOL = "http/protobuf";
    ANTIGRAVITY_OTEL_LOGS_EXPORTER = "otlp";
    # The collector has no traces pipeline.
    ANTIGRAVITY_OTEL_TRACES_EXPORTER = "none";
  };
in
{
  config = {
    # User services on Linux, including the Hyperspace launcher and the
    # sessions that it starts.
    systemd.user.sessionVariables = lib.mkIf pkgs.stdenv.hostPlatform.isLinux agyOtel;
    # launchd does not read environment.d.
    custom.hyperspace-launcher.environment = lib.mkIf pkgs.stdenv.hostPlatform.isDarwin agyOtel;
  };
}
