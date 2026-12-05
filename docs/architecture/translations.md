# Translations

Translation strings are flat JSON dictionaries under
`resources/translations/`; the key is `Context.Text` and the value is the text
for one locale. `TranslationManager` loads the file for the selected locale at
startup. English (`en_US`) is the source language, so its values must match the
text used in code. Coverage is enforced by `tests/unit/test_translations.py`;
the workflow is described in `docs/developer_guide/translation.md`.

## Version metadata

The bundled translations carry their versions in
`resources/translations/metadata.json`:

```json
{
  "en_US": {"version": "1.0.0", "name": "English"},
  "pl_PL": {"version": "1.0.0", "name": "Polski"}
}
```

Bump a language version when its `resources/translations/<id>.json` changes.
The version is independent of the application version: a translation can be
released without changing the application and several languages can move at
their own pace. `name` is optional and reserved for a future language picker.

## Translation package format

A package is a zip of one translation directory (or the two files at the
archive root):

- `metadata.json` — `{"id": "pl_PL", "version": "1.1.0", "name": "Polski"}`.
  `id` starts with two or three lowercase letters and may continue with
  underscore-separated segments (`pl_PL`, `zh_Hans_CN`); `version` uses digits
  and dots; `name` is optional.
- `translations.json` — an object whose keys are `Context.Text` and whose
  values are non-empty strings. A package does not have to be complete: keys
  missing from it are taken from the bundled translation.

The file name is `<id>-<version>.zip`. The installer extracts the package to
`~/.config/QuickFile/translations/<id>` and replaces the previous version
atomically. It rejects symlinks, paths outside the translation directory,
packages with more than one `metadata.json`, malformed JSON and non-string or
empty values.

Build and install:

```bash
python scripts/build_translation_package.py --all
python scripts/build_translation_package.py pl_PL
python -m app.translation_installer dist/translations/pl_PL-1.0.0.zip
```

## Merge order

`TranslationManager` reads the bundled JSON first and then merges the installed
package over it:

1. bundled `resources/translations/<id>.json`,
2. installed `~/.config/QuickFile/translations/<id>/translations.json`.

Keys from the package win; keys that only exist in the application keep their
bundled text. This is why an application update does not silently lose new
strings when an older language package is still installed. A package for a
locale that is not bundled is combined with the English fallback, so a new
language can be installed without changing the application.

The merged text is loaded at startup. Installing a package updates the files on
disk immediately, but already visible widgets keep their current text until
QuickFile is restarted.

## Translation feed

Every release publishes the built translation packages and a
`translation-index.json` asset next to the plugin and theme indexes. The
publishing step uploads the packages first and the indexes last, and lists every
asset in `SHA256SUMS`.

The feed is read from the release selected by the update channel, so a beta
user can receive a translation published with a pre-release:

```
https://github.com/dawciobiel/QuickFile/releases/download/<tag>/translation-index.json
```

The index is a JSON object:

```json
{
  "schema_version": 1,
  "translations": [
    {
      "id": "pl_PL",
      "version": "1.0.0",
      "file": "pl_PL-1.0.0.zip",
      "sha256": "…64 lowercase hex characters…",
      "size": 1234
    }
  ]
}
```

One entry per locale id. A newer `schema_version` is an error; unknown fields
are ignored. A malformed entry invalidates the whole index, so a client never
installs from a partially understood feed.

`app.translation_updater` compares the feed with the effective versions: the
installed package wins over the bundled version. Only locales that are already
available (bundled or installed) are updated, and only when the feed version is
strictly newer. The download is verified against the declared size and SHA-256,
the package identity must match the feed entry, and only then does the
installer replace `~/.config/QuickFile/translations/<id>`. The update is
explicit: **Settings → General → Check for Translation Updates** shows the list
and asks before installing. Nothing runs in the background.

Specification of the application update check: `docs/architecture/update-check.md`.
