# Configuration and UI files

Two kinds of files are deliberately excluded from the resource update feed:
user configuration and `.ui` layouts. They follow different rules because they
are either user data or coupled to the Python code.

## Settings (`settings.json`)

User settings live at `~/.config/QuickFile/settings.json`. An application
update never replaces this file. `app.settings_manager.SettingsManager` loads
it as a merge:

1. Start from the defaults built into the current version.
2. Apply every value saved by the user on top.
3. Keep defaults for keys that the saved file does not contain.

As a result:

- a new option introduced by an update appears immediately with its default
  value,
- existing user choices are preserved,
- removed or renamed options in the file are ignored by the application but
  are not destroyed,
- a corrupt file falls back to defaults instead of blocking startup.

This makes a dedicated configuration feed unnecessary: the code that
introduces a setting also introduces its default. Plugin options follow the
same rule through the `plugin_settings` mapping.

Tests: `tests/unit/test_settings_merge.py`.

## UI layouts (`.ui` files)

`.ui` files are loaded with `get_resource_path("ui/...")` and are coupled to
the Python widgets that call `uic.loadUi`. Object names, signal names and
widget classes must match the code that loads them.

Because of that:

- `.ui` files are shipped with the application (wheel and PyInstaller bundle),
  not installed by `app.resource_installer`,
- `ui` is **not** a member of `RESOURCE_FAMILIES`,
- `get_resource_path()` never overlays a `.ui` file from the user resource
  directory,
- UI changes reach the user together with the application version that
  understands them.

If UI layouts ever become independently updatable, the package metadata must
declare the exact application version it is compatible with and the installer
must refuse a mismatch. Until then, a separate UI feed is intentionally absent.

Tests: `tests/unit/test_resource_path.py` and
`tests/unit/test_resource_installer.py`.

## Summary

| Kind | Storage | Updated by |
| --- | --- | --- |
| Settings | `~/.config/QuickFile/settings.json` | merged at load; never replaced |
| UI layouts | `ui/` in the installation | application update |
| Icons, images, sounds | `~/.config/QuickFile/resources/<id>/` | `resource-index.json` feed |

See `docs/architecture/resources.md` and `docs/architecture/update-check.md`.
