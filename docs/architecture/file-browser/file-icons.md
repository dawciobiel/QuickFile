# File icons

The flat view shows an icon for every entry. The icon comes from the type
group of the file, not from a single generic file icon.

## Catalog

The catalog lives inside the view plugin:

- `plugins/org.quickfile/flat_view/<version>/file_type_groups.json`
- `plugins/org.quickfile/flat_view/<version>/icons/*.svg`

The catalog defines the folder icon, the default group and an ordered list of
groups. Each group has a `name`, an `icon` and any of:

- `extensions` — lower-case extensions without a dot.
- `names` — exact lower-case file names, for files such as `Makefile`.
- `patterns` — `fnmatch` patterns for test files.

Matching order is the order in the catalog. A group with `patterns` only
matches through those patterns; its `extensions` list narrows the patterns to
code and data files, so `test_widget.py` is a test but `test_photo.png` stays
an image. A group without `patterns` matches an exact name or an extension.
Anything else uses the `default` group.

Current groups: `tests`, `code`, `documents`, `images`, `video`, `audio`,
`archives`, `binaries`, `other`, plus `folder` for directories.

## Icons

The SVG files are 24×24 outlines with a black stroke. The view renders them at
16, 24 and 32 pixels and tints every visible pixel with the theme `icon_color`
(falling back to `foreground`). The tint keeps the icons readable on light and
dark themes. If an icon file is missing or invalid, the view falls back to
`QFileIconProvider`.

The model emits the icon from `DecorationRole` for the name column. A theme
change updates the tint and invalidates the icon cache.

## Adding a type

Add the extension, name or pattern to the matching group in
`file_type_groups.json`. Add a new group and SVG when no existing icon fits.
Run `python -m pytest tests/unit/test_flat_view_icons.py`.
