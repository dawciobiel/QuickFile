# Themes

A theme is a directory under `resources/themes/<name>/`:

- `palette.json` — named colours used by the stylesheet.
- `style.qss` — Qt stylesheet with `@@key@@` placeholders.
- `file_styles.json` — optional per-extension colours for the file views.
- `metadata.json` — `id` and `version` used by the package format.

`ThemeManager.apply_theme` loads the palette, replaces every `@@key@@`
placeholder with the palette value and applies the result to the
`QApplication`. A placeholder without a palette key is logged as an error, and
`tests/unit/test_theme_menu_style.py` fails the build for it.

## User themes

`ThemeManager` looks for themes in two places:

1. `resources/themes/<id>/` — themes bundled with the application.
2. `~/.config/QuickFile/themes/<id>/` — themes installed by the user.

A user theme with the same `id` replaces the bundled one; the remaining user
themes are added to the list. The user directory is not created at startup — it
appears when the first package is installed.

## Theme package format

A package is a zip of one theme directory (or the theme files at the archive
root):

- `metadata.json` — `{"id": "nord", "version": "1.0.0", "name": "Nord"}`.
  `id` uses lowercase letters, digits, dots, dashes and underscores; `version`
  uses digits and dots; `name` is optional.
- `palette.json` — an object with colours.
- `style.qss` — a stylesheet whose `@@key@@` placeholders must all exist in the
  palette.
- `file_styles.json` — optional object.

The file name is `<id>-<version>.zip`. The installer extracts the package to
`~/.config/QuickFile/themes/<id>` and replaces the previous version atomically.
It rejects symlinks, paths outside the theme directory and packages with more
than one `metadata.json`.

Build and install:

```bash
python scripts/build_theme_package.py --all
python scripts/build_theme_package.py resources/themes/dark
python -m app.theme_installer dist/themes/nord-1.0.0.zip
```

## Menu contract

An open menu has to stand out from the window chrome:

- `menu_background` is lighter than `background` (toolbar, status bar) and
  `alternate_background` (file panel rows).
- `menu_border` is visibly different from `menu_background`, so the menu has a
  clear outline.
- `QMenu` uses `menu_background` and `menu_border`.
- `QMenu::item:selected` uses `selection_background` and
  `selection_foreground`.
- `QMenu::item:disabled` uses `disabled_foreground`.

In the light theme white is the lightest available colour, so the menu
background is `#FFFFFF` and the border provides the separation from the white
file panels.

## Adding a theme

Create the directory, add `metadata.json` with `id` and `version`, provide
`palette.json` with every key used by `style.qss`, and run
`python -m pytest tests/unit/test_theme_menu_style.py`. Package it with
`python scripts/build_theme_package.py resources/themes/<name>`.
