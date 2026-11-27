# FreeCAD keeps preferences in user.cfg together with state that changes on
# each run (recent files, window layout), so wlrenv does not track that file.
# FreeCAD runs this file at each start, before the GUI reads its preferences.
# It sets only the keys below, and it overwrites changes made in the
# preferences dialog. If you remove a key here, the value stays in user.cfg.

import FreeCAD as App

SETTINGS: dict[str, dict[str, bool | int | float | str]] = {
    "BaseApp/Preferences/Shortcut/Settings": {
        "Std_Delete": "Backspace",
    },
}


def apply_settings() -> None:
    for group_path, values in SETTINGS.items():
        group = App.ParamGet(f"User parameter:{group_path}")
        for name, value in values.items():
            # bool is a subclass of int, so check it first.
            if isinstance(value, bool):
                group.SetBool(name, value)
            elif isinstance(value, int):
                group.SetInt(name, value)
            elif isinstance(value, float):
                group.SetFloat(name, value)
            else:
                group.SetString(name, value)


apply_settings()
