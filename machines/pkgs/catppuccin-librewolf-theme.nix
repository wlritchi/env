# Catppuccin static theme for LibreWolf. The output is the XPI file.
#
# Catppuccin's Firefox port publishes only Firefox Color links, and Firefox
# Color keeps its theme in extension storage, which home-manager cannot set.
# This theme uses the same colors as the Firefox Color link for the flavor and
# accent.

{
  lib,
  runCommand,
  writeText,
  zip,
}:

let
  extensionId = "catppuccin-macchiato-rosewater@wlrenv";

  # Catppuccin Macchiato
  base = "#24273a";
  mantle = "#1e2030";
  crust = "#181926";
  text = "#cad3f5";
  overlay0 = "#6e738d";
  accent = "#f4dbd6"; # rosewater

  manifest = writeText "manifest.json" (
    builtins.toJSON {
      manifest_version = 2;
      name = "Catppuccin Macchiato Rosewater";
      version = "1.0";
      browser_specific_settings.gecko.id = extensionId;
      theme.colors = {
        frame = crust;
        frame_inactive = crust;
        tab_background_text = text;
        tab_background_separator = accent;
        tab_line = accent;
        tab_loading = accent;
        tab_selected = base;
        tab_text = text;
        toolbar = base;
        toolbar_text = text;
        toolbar_bottom_separator = base;
        toolbar_vertical_separator = accent;
        toolbar_field = mantle;
        toolbar_field_text = text;
        toolbar_field_border = base;
        toolbar_field_focus = base;
        toolbar_field_border_focus = accent;
        toolbar_field_highlight = accent;
        toolbar_field_highlight_text = base;
        toolbar_field_separator = accent;
        button_background_active = overlay0;
        icons = accent;
        icons_attention = accent;
        popup = base;
        popup_text = text;
        popup_border = accent;
        popup_highlight = overlay0;
        popup_highlight_text = text;
        sidebar = base;
        sidebar_text = text;
        sidebar_border = accent;
        sidebar_highlight = accent;
        sidebar_highlight_text = crust;
        ntp_background = crust;
        ntp_text = text;
      };
    }
  );
in
# Keep the .xpi suffix on the store path used as the policy install_url
runCommand "catppuccin-librewolf-theme.xpi"
  {
    nativeBuildInputs = [ zip ];
    passthru = { inherit extensionId; };
    meta.license = lib.licenses.mit;
  }
  ''
    cp ${manifest} manifest.json
    touch -d @315532800 manifest.json
    zip -X $out manifest.json
  ''
