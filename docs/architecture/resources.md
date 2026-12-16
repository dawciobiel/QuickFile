# Resource packages

This document describes how QuickFile updates its own icons, images and
notification sounds without replacing the application. It follows the same
explicit, verified model as themes and translations.

## Scope

An update package may contain files from three bundled families:

- `icons` — `resources/icons/`, including `fonts.google.com/`
- `images` — `resources/images/`
- `sounds` — `resources/sounds/` (notification sounds)

Everything else under `resources/` (themes, translations, `ui/`, config) is
**not** updatable this way. `.ui` files are coupled to the Python code and ship
with the application; configuration is user data and is merged at load. See
`docs/architecture/configuration.md` for the full policy.

## Package format

A package is a zip named `<id>-<version>.zip` containing `metadata.json` at its
root and the payload files next to it:

```
metadata.json
cancel.svg
fonts.google.com/copy.svg
```

```json
{
  "id": "icons",
  "version": "1.0.1",
  "name": "Icons"
}
```

- `id` must be one of the updatable families and match the archive name.
- `version` is digits and dots; it is independent of the application version.
- `name` is optional and informational.
- Every payload file must be a regular file whose suffix matches its family:
  images for `icons`/`images` (`.svg`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.ico`,
  `.icns`, `.bmp`, `.webp`) and audio for `sounds` (`.wav`, `.ogg`, `.mp3`,
  `.flac`). A family cannot ship another family's suffix.
- Absolute paths, `..`, backslashes, drive letters and symlinks are refused
  before anything is installed.

The bundled versions are declared in `resources/resource-packages.json`:

```json
{
  "icons": {"name": "Icons", "version": "1.0.1"},
  "images": {"name": "Images", "version": "1.0.0"},
  "sounds": {"name": "Sounds", "version": "1.0.0"}
}
```

Bump the family version whenever one of its files changes. The package is built
from the bundled directory, so its content always matches the declared version.

## Installation

`app.resource_installer` validates a directory or a zip and installs it to:

```
~/.config/QuickFile/resources/<id>/
```

Reinstalling a family replaces the previous directory atomically: the new
package is staged next to the target and swapped in only after validation. A
failed install leaves the previous version untouched.

The installed directory keeps `metadata.json` next to the payload, which is how
`read_resource_versions()` discovers the effective version.

## Restoring bundled resources

The Settings group shows, for every family, whether the executable is using the
bundled copy or an installed package and which versions are involved.
**Restore Bundled Resources** removes the installed directories and returns to
the files shipped with QuickFile:

- the user is asked for confirmation first,
- only the whitelisted family directories under
  `~/.config/QuickFile/resources/` are deleted,
- unrelated directories (including unknown or manually created ones) are left
  untouched,
- the change takes effect after a restart.

`app.resource_installer.remove_installed_resources()` performs the deletion and
returns the removed family ids. It never follows symlinks outside the resource
root.

## Overlay

`utils.resource_path.get_resource_path()` checks the user directory **per file**
before the bundled copy:

1. `~/.config/QuickFile/resources/<family>/<relative path>` when it is a file
2. `resources/<relative path>` from the application

The overlay applies only to `icons`, `images` and `sounds`, only to relative
paths, and only when the requested target is a file. A package may therefore
contain just the changed files; resources that only exist in the application
keep working. This also means an update cannot shadow a theme, a translation, a
`.ui` file or a configuration file.

## Application icon

**Settings → Appearance → Application Icon** chooses the icon used for the
main window and the application. The combo lists the bundled variants from
`resources/icons/app_icon*.ico` and the 3D icons `app_icon_3d_*.png`/`.jpg`;
**Choose Custom Icon...** accepts a local image file that Qt can load and
rejects files that are not valid images.

The selection is stored in `settings.json` under `app_icon`:

- the default is `resources/icons/app_icon.ico`,
- bundled choices keep their `resources/icons/...` path and are resolved with
  `get_resource_path()`, so an installed icon package can override them,
- a custom choice stores the chosen absolute file path.

`app/application_icon.py` applies the icon with `QApplication.setWindowIcon()`
and `MainWindow.setWindowIcon()`. `MainWindow` loads the configured icon at
startup, and saving Settings applies a changed icon immediately. A missing,
relative-unknown or unreadable selection falls back to `app_icon.ico` so a
broken setting never prevents startup.

Tests: `tests/unit/test_application_icon.py` and
`tests/unit/test_main_window_icon.py`.

## Resource feed

Each release publishes `resource-index.json`:

```json
{
  "schema_version": 1,
  "resources": [
    {
      "id": "icons",
      "version": "1.0.1",
      "file": "icons-1.0.1.zip",
      "sha256": "<64 lowercase hex>",
      "size": 12345
    }
  ]
}
```

The feed is read from the release tag selected by the stable/beta update
channel, exactly like the application, theme and translation checks.
`app.resource_updater`:

- refuses unknown schema versions, duplicate ids and malformed entries,
- updates only families that are already available (bundled or installed),
- updates only when the feed version is strictly newer,
- downloads with a size limit, verifies size and SHA-256, then requires the
  package identity to match the feed entry before calling the installer.

## User interface

**Settings → Appearance → Icons, Images and Sounds → Check for Resource
Updates** reads the feed, lists newer families and asks before installing. New
files take effect after restarting QuickFile; the dialog says so.

## Publishing

`scripts/build_resource_package.py` builds deterministic packages and verifies
its own output by installing it into a scratch directory:

```bash
python scripts/build_resource_package.py --all --output dist/resources
```

`scripts/publish_plugin_packages.py --resources dist/resources` uploads the
packages, writes `resource-index.json` and includes both in `SHA256SUMS`. The
release workflow runs the same steps for every tag.
