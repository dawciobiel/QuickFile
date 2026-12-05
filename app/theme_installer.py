# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Install a theme package into the user theme directory.

A package is a zip of one theme directory, or that directory itself. The
archive is validated before anything is moved into place: metadata, palette,
stylesheet placeholders and every archive path. Reinstalling the same theme
replaces the previous version atomically, which the later update stage needs.

Specification: ``docs/architecture/themes.md``.
"""

import argparse
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from app.translation_manager import translation_manager

THEME_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
VERSION_PATTERN = re.compile(r"^\d+(\.\d+)*$")
PLACEHOLDER_PATTERN = re.compile(r"@@(\w+)@@")
IGNORED_DIRECTORIES = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)


class ThemeInstallationError(Exception):
    """Raised when a theme package cannot be installed safely."""


@dataclass(frozen=True)
class ThemeMetadata:
    theme_id: str
    version: str
    name: Optional[str] = None


@dataclass(frozen=True)
class InstalledTheme:
    theme_id: str
    version: str
    path: str


def default_themes_dir() -> str:
    return os.path.join(os.path.expanduser("~/.config/QuickFile"), "themes")


def install(
    source, dest: Optional[str] = None, expected: Optional[Tuple[str, str]] = None
) -> InstalledTheme:
    """Install one theme package into ``dest``.

    ``expected`` is an optional ``(id, version)`` pair. When given, a package
    that contains another theme is refused before it replaces anything; the
    updater uses this to keep the feed and the installed copy in sync.
    """
    source = os.fspath(source)
    destination_root = os.path.abspath(dest or default_themes_dir())

    if not os.path.exists(source):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "Theme package not found: {source}"
            ).format(source=source)
        )

    os.makedirs(destination_root, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".install-", dir=destination_root)
    try:
        package_root = _materialise(source, os.path.join(staging, "package"))
        metadata = validate_theme_directory(package_root)
        if expected is not None and (
            metadata.theme_id, metadata.version
        ) != tuple(expected):
            expected_id, expected_version = expected
            raise ThemeInstallationError(
                translation_manager.translate(
                    "ThemeInstaller",
                    "Package contains theme {theme_id} {version}, expected "
                    "{expected_id} {expected_version}.",
                ).format(
                    theme_id=metadata.theme_id,
                    version=metadata.version,
                    expected_id=expected_id,
                    expected_version=expected_version,
                )
            )
        target = os.path.join(destination_root, metadata.theme_id)
        _replace(package_root, target, destination_root)
        return InstalledTheme(
            theme_id=metadata.theme_id,
            version=metadata.version,
            path=target,
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def read_theme_versions(directory: str) -> Dict[str, str]:
    """Return ``{id: version}`` for every readable theme in ``directory``.

    Directories without valid metadata are skipped: a bundled theme from an
    older installation may predate ``metadata.json`` and must not break the
    discovery of the others.
    """
    versions: Dict[str, str] = {}
    if not os.path.isdir(directory):
        return versions

    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        if not os.path.isdir(path):
            continue
        try:
            metadata = _read_metadata(path)
        except ThemeInstallationError:
            continue

        theme_id = metadata.get("id")
        version = metadata.get("version")
        if (
            isinstance(theme_id, str)
            and THEME_ID_PATTERN.match(theme_id)
            and isinstance(version, str)
            and VERSION_PATTERN.match(version)
        ):
            versions[theme_id] = version
    return versions


def validate_theme_directory(path: str) -> ThemeMetadata:
    """Validate a theme directory and return its metadata."""
    metadata = _read_metadata(path)
    theme_id = _require_string(metadata, "id")
    if not THEME_ID_PATTERN.match(theme_id):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Invalid theme id {id!r}; expected lowercase letters, digits, "
                "dots, dashes or underscores.",
            ).format(id=theme_id)
        )

    version = _require_string(metadata, "version")
    if not VERSION_PATTERN.match(version):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Invalid theme version {version!r}; expected digits and dots.",
            ).format(version=version)
        )

    name = metadata.get("name")
    if name is not None:
        name = _require_string(metadata, "name")

    _validate_files(path)
    return ThemeMetadata(
        theme_id=theme_id,
        version=version,
        name=name,
    )


def _materialise(source: str, target: str) -> str:
    if os.path.isdir(source):
        _copy_tree(source, target)
    else:
        _extract_archive(source, target)
    return _locate_theme_root(target)


def _copy_tree(source: str, target: str) -> None:
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = [
            name for name in dirnames if name not in IGNORED_DIRECTORIES
        ]
        relative = os.path.relpath(dirpath, source)
        destination_dir = (
            target if relative == "." else os.path.join(target, relative)
        )
        os.makedirs(destination_dir, exist_ok=True)

        for filename in filenames:
            if filename.endswith(IGNORED_SUFFIXES):
                continue
            shutil.copy2(
                os.path.join(dirpath, filename),
                os.path.join(destination_dir, filename),
            )


def _extract_archive(archive_path: str, target: str) -> None:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as error:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "{archive} is not a readable zip archive: {error}",
            ).format(archive=archive_path, error=error)
        )

    with archive:
        for info in archive.infolist():
            _validate_member(info)
            if info.is_dir():
                continue
            relative = _safe_relative_path(info.filename)
            if relative is None:
                continue

            destination = os.path.join(target, relative)
            os.makedirs(os.path.dirname(destination) or target, exist_ok=True)
            with archive.open(info) as source, open(destination, "wb") as output:
                shutil.copyfileobj(source, output)


def _validate_member(info: zipfile.ZipInfo) -> None:
    mode = info.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Package contains a symlink ({name}); symlinks are not allowed.",
            ).format(name=info.filename)
        )


def _safe_relative_path(name: str) -> Optional[str]:
    """Reject escaping paths; return ``None`` for entries to skip."""
    if "\\" in name or ":" in name.split("/")[0]:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "Package contains an invalid path: {name!r}"
            ).format(name=name)
        )

    parts = name.split("/")
    if name.startswith("/") or ".." in parts:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Package contains a path outside the theme directory: {name!r}",
            ).format(name=name)
        )

    parts = [part for part in parts if part not in ("", ".")]
    if not parts:
        return None
    if parts[0] in IGNORED_DIRECTORIES or parts[-1].endswith(IGNORED_SUFFIXES):
        return None
    return os.path.join(*parts)


def _locate_theme_root(base: str) -> str:
    roots = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [
            name for name in dirnames if name not in IGNORED_DIRECTORIES
        ]
        if "metadata.json" in filenames:
            roots.append(dirpath)

    if len(roots) != 1:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Package must contain exactly one metadata.json, found {count}.",
            ).format(count=len(roots))
        )

    root = roots[0]
    relative = os.path.relpath(root, base)
    if relative == ".":
        return root

    wrapper = relative.split(os.sep)
    if len(wrapper) != 1:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "metadata.json must be at the package root or in a single "
                "top-level directory.",
            )
        )

    extra = set(os.listdir(base)) - IGNORED_DIRECTORIES - {wrapper[0]}
    if extra:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "Package has entries outside the theme directory: {entries}",
            ).format(entries=", ".join(sorted(extra)))
        )
    return root


def _read_metadata(package_root: str) -> dict:
    metadata_path = os.path.join(package_root, "metadata.json")
    try:
        with open(metadata_path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "Cannot read metadata.json: {error}"
            ).format(error=error)
        )

    if not isinstance(metadata, dict):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "metadata.json must contain an object."
            )
        )
    return metadata


def _require_string(metadata: dict, field: str) -> str:
    value = metadata.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "metadata.json must define a non-empty {field}.",
            ).format(field=field)
        )
    return value.strip()


def _validate_files(theme_path: str) -> None:
    palette_path = os.path.join(theme_path, "palette.json")
    if not os.path.isfile(palette_path):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "palette.json is missing from the theme."
            )
        )
    try:
        with open(palette_path, encoding="utf-8") as handle:
            palette = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "Cannot read palette.json: {error}"
            ).format(error=error)
        )
    if not isinstance(palette, dict):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "palette.json must contain an object."
            )
        )

    stylesheet_path = os.path.join(theme_path, "style.qss")
    if not os.path.isfile(stylesheet_path):
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "style.qss is missing from the theme."
            )
        )
    try:
        with open(stylesheet_path, encoding="utf-8") as handle:
            stylesheet = handle.read()
    except OSError as error:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller", "Cannot read style.qss: {error}"
            ).format(error=error)
        )

    missing = sorted(
        key
        for key in set(PLACEHOLDER_PATTERN.findall(stylesheet))
        if key not in palette
    )
    if missing:
        raise ThemeInstallationError(
            translation_manager.translate(
                "ThemeInstaller",
                "palette.json does not define {keys} used by style.qss.",
            ).format(keys=", ".join(missing))
        )

    file_styles_path = os.path.join(theme_path, "file_styles.json")
    if os.path.isfile(file_styles_path):
        try:
            with open(file_styles_path, encoding="utf-8") as handle:
                file_styles = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            raise ThemeInstallationError(
                translation_manager.translate(
                    "ThemeInstaller", "Cannot read file_styles.json: {error}"
                ).format(error=error)
            )
        if not isinstance(file_styles, dict):
            raise ThemeInstallationError(
                translation_manager.translate(
                    "ThemeInstaller", "file_styles.json must contain an object."
                )
            )


def _replace(package_root: str, target: str, destination_root: str) -> None:
    backup = None
    if os.path.lexists(target):
        backup = os.path.join(
            destination_root, f".old-{uuid.uuid4().hex}"
        )
        os.replace(target, backup)

    try:
        os.replace(package_root, target)
    except Exception:
        if backup is not None and not os.path.lexists(target):
            os.replace(backup, target)
        raise
    else:
        if backup is not None:
            _remove_path(backup)


def _remove_path(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        os.remove(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.theme_installer",
        description="Install a QuickFile theme package.",
    )
    parser.add_argument("package", help="Theme directory or zip package.")
    parser.add_argument(
        "--dest",
        default=None,
        help="Destination directory (default: ~/.config/QuickFile/themes).",
    )
    arguments = parser.parse_args(argv)

    try:
        installed = install(arguments.package, arguments.dest)
    except (ThemeInstallationError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(
        f"Installed theme {installed.theme_id} {installed.version} "
        f"to {installed.path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
