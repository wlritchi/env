# FreeCAD keeps preferences in user.cfg together with state that changes on
# each run (recent files, window layout), so wlrenv does not track that file.
# FreeCAD runs this file at each start, before the GUI reads its preferences.
# It sets only the keys below, and it overwrites changes made in the
# preferences dialog. If you remove a key here, the value stays in user.cfg.

import FreeCAD as App

_WLR_SETTINGS: dict[str, dict[str, bool | int | float | str]] = {
    "BaseApp/Preferences/Shortcut/Settings": {
        "Std_Delete": "Backspace",
    },
}

# FreeCAD runs this file with exec() and separate globals and locals. Thus a
# function defined here cannot see the names above, so the loop is at the top
# level. The names have a prefix because they stay in a namespace that FreeCAD
# shares between add-ons.
for _wlr_group_path, _wlr_values in _WLR_SETTINGS.items():
    _wlr_group = App.ParamGet(f"User parameter:{_wlr_group_path}")
    for _wlr_name, _wlr_value in _wlr_values.items():
        # bool is a subclass of int, so check it first.
        if isinstance(_wlr_value, bool):
            _wlr_group.SetBool(_wlr_name, _wlr_value)
        elif isinstance(_wlr_value, int):
            _wlr_group.SetInt(_wlr_name, _wlr_value)
        elif isinstance(_wlr_value, float):
            _wlr_group.SetFloat(_wlr_name, _wlr_value)
        else:
            _wlr_group.SetString(_wlr_name, _wlr_value)
