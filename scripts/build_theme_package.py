# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Build installable theme packages.

A package is a zip of one theme directory, exactly the layout
``app.theme_installer`` accepts. The build ends by installing its own output,
so a package the installer would refuse never reaches a release.

Output is deterministic: sorted entries, fixed timestamps and deflate, so two
builds of the same tree are byte-identical.

Specification: ``docs/architecture/themes.md``.
"""

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.theme_installer import (  # noqa: E402
    ThemeInstallationError,
    install,
    validate_theme_directory,
)

EXCLUDED_DIRECTORIES = {"__pycache__"}
EXCLUDED_SUFFIXES = (".pyc",)
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
DEFAULT_OUTPUT = os.path.join(PROJECT_ROOT, "dist", "themes")


class ThemePackageError(Exception):
    """Raised when a theme directory cannot be turned into a package."""


def build_package(
    theme_path, output_dir: Optional[str] = None
) -> Path:
    """Build and verify the package for one theme directory."""
    theme_path = os.path.abspath(os.fspath(theme_path))
    if not os.path.isdir(theme_path):
        raise ThemePackageError(f"Theme directory not found: {theme_path}")

    try:
        metadata = validate_theme_directory(theme_path)
    except ThemeInstallationError as error:
        raise ThemePackageError(f"{theme_path}: {error}") from error

    destination = os.path.abspath(output_dir or DEFAULT_OUTPUT)
    os.makedirs(destination, exist_ok=True)
    package_path = (
        Path(destination) / f"{metadata.theme_id}-{metadata.version}.zip"
    )

    entries = _collect_entries(theme_path)
    _write_archive(package_path, theme_path, entries)
    _verify_package(package_path, metadata)
    return package_path


def _collect_entries(root: str) -> List[str]:
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name for name in dirnames if name not in EXCLUDED_DIRECTORIES
        )
        for filename in sorted(filenames):
            if filename.endswith(EXCLUDED_SUFFIXES):
                continue
            absolute = os.path.join(dirpath, filename)
            entries.append(os.path.relpath(absolute, root))
    return sorted(entries)


def _write_archive(package_path: Path, root: str, entries: List[str]) -> None:
    with zipfile.ZipFile(
        package_path, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for relative in entries:
            info = zipfile.ZipInfo(
                relative.replace(os.sep, "/"), date_time=FIXED_TIMESTAMP
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            with open(os.path.join(root, relative), "rb") as handle:
                archive.writestr(info, handle.read())


def _verify_package(package_path: Path, metadata) -> None:
    """Install the package into a scratch directory, like a user would."""
    with tempfile.TemporaryDirectory() as scratch:
        try:
            installed = install(
                package_path, dest=os.path.join(scratch, "themes")
            )
        except ThemeInstallationError as error:
            raise ThemePackageError(
                f"{package_path.name} failed installer validation: {error}"
            ) from error

        if (
            installed.theme_id != metadata.theme_id
            or installed.version != metadata.version
        ):
            raise ThemePackageError(
                f"{package_path.name} installed as "
                f"{installed.theme_id} {installed.version}."
            )


def _theme_directories(source_root: str) -> List[str]:
    if not os.path.isdir(source_root):
        raise ThemePackageError(f"Theme source root not found: {source_root}")

    return [
        os.path.join(source_root, name)
        for name in sorted(os.listdir(source_root))
        if os.path.isdir(os.path.join(source_root, name))
        and not name.startswith("__")
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/build_theme_package.py",
        description="Build installable packages for QuickFile themes.",
    )
    parser.add_argument(
        "theme",
        nargs="?",
        help="Theme directory to package.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Package every theme under --source-root.",
    )
    parser.add_argument(
        "--source-root",
        default=os.path.join(PROJECT_ROOT, "resources", "themes"),
        help="Root scanned by --all (default: resources/themes/).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help=f"Output directory (default: {DEFAULT_OUTPUT}).",
    )
    arguments = parser.parse_args(argv)

    if not arguments.all and not arguments.theme:
        parser.error("provide a theme directory or use --all")

    try:
        if arguments.all:
            paths = _theme_directories(arguments.source_root)
            packages = [
                build_package(path, arguments.output) for path in paths
            ]
        else:
            packages = [build_package(arguments.theme, arguments.output)]
    except (ThemePackageError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    for package in packages:
        print(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
