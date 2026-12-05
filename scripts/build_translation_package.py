# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Build installable translation packages.

A package is a zip containing ``metadata.json`` and ``translations.json``,
exactly the layout ``app.translation_installer`` accepts. The build ends by
installing its own output, so a package the installer would refuse never
reaches a release.

Output is deterministic: sorted entries, fixed timestamps and deflate, so two
builds of the same source are byte-identical.

Specification: ``docs/architecture/translations.md``.
"""

import argparse
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.translation_installer import (  # noqa: E402
    TRANSLATION_ID_PATTERN,
    VERSION_PATTERN,
    TranslationInstallationError,
    install,
)

FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
DEFAULT_SOURCE = os.path.join(PROJECT_ROOT, "resources", "translations")
DEFAULT_OUTPUT = os.path.join(PROJECT_ROOT, "dist", "translations")
METADATA_NAME = "metadata.json"


class TranslationPackageError(Exception):
    """Raised when a translation cannot be turned into a package."""


def build_package(
    translation_id: str,
    source_root: Optional[str] = None,
    output_dir: Optional[str] = None,
) -> Path:
    """Build and verify the package for one locale."""
    source_root = os.path.abspath(source_root or DEFAULT_SOURCE)
    metadata = _read_metadata(source_root)
    info = metadata.get(translation_id)
    if not isinstance(info, dict):
        raise TranslationPackageError(
            f"metadata.json does not describe {translation_id}."
        )

    version = info.get("version")
    if not isinstance(version, str) or not VERSION_PATTERN.match(version):
        raise TranslationPackageError(
            f"Invalid version {version!r} for {translation_id}."
        )
    if not TRANSLATION_ID_PATTERN.match(translation_id):
        raise TranslationPackageError(
            f"Invalid language id {translation_id!r}."
        )

    source_path = os.path.join(source_root, f"{translation_id}.json")
    translations = _read_translations(source_path, translation_id)

    metadata_document = {"id": translation_id, "version": version}
    name = info.get("name")
    if isinstance(name, str) and name.strip():
        metadata_document["name"] = name.strip()

    destination = os.path.abspath(output_dir or DEFAULT_OUTPUT)
    os.makedirs(destination, exist_ok=True)
    package_path = (
        Path(destination) / f"{translation_id}-{version}.zip"
    )

    _write_archive(
        package_path, metadata_document, translations
    )
    _verify_package(package_path, translation_id, version)
    return package_path


def _read_metadata(source_root: str) -> dict:
    path = os.path.join(source_root, METADATA_NAME)
    try:
        with open(path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise TranslationPackageError(
            f"Cannot read {path}: {error}"
        ) from error
    if not isinstance(metadata, dict):
        raise TranslationPackageError(
            f"{path} must contain an object."
        )
    return metadata


def _read_translations(path: str, translation_id: str) -> dict:
    if not os.path.isfile(path):
        raise TranslationPackageError(
            f"{translation_id}.json not found at {path}."
        )
    try:
        with open(path, encoding="utf-8") as handle:
            translations = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise TranslationPackageError(
            f"Cannot read {path}: {error}"
        ) from error
    if not isinstance(translations, dict):
        raise TranslationPackageError(
            f"{path} must contain an object."
        )
    return translations


def _write_archive(
    package_path: Path, metadata: dict, translations: dict
) -> None:
    entries = {
        METADATA_NAME: _render(metadata),
        "translations.json": _render(translations),
    }
    with zipfile.ZipFile(
        package_path, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, entries[name].encode("utf-8"))


def _render(document: dict) -> str:
    return (
        json.dumps(
            document,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n"
    )


def _verify_package(
    package_path: Path, translation_id: str, version: str
) -> None:
    """Install the package into a scratch directory, like a user would."""
    with tempfile.TemporaryDirectory() as scratch:
        try:
            installed = install(
                package_path,
                dest=os.path.join(scratch, "translations"),
            )
        except TranslationInstallationError as error:
            raise TranslationPackageError(
                f"{package_path.name} failed installer validation: {error}"
            ) from error

        if (
            installed.translation_id != translation_id
            or installed.version != version
        ):
            raise TranslationPackageError(
                f"{package_path.name} installed as "
                f"{installed.translation_id} {installed.version}."
            )


def _translation_ids(source_root: str) -> List[str]:
    metadata = _read_metadata(source_root)
    return sorted(
        key
        for key, info in metadata.items()
        if isinstance(key, str) and isinstance(info, dict)
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/build_translation_package.py",
        description="Build installable packages for QuickFile translations.",
    )
    parser.add_argument(
        "translation",
        nargs="?",
        help="Locale id to package, for example pl_PL.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Package every locale listed in metadata.json.",
    )
    parser.add_argument(
        "--source-root",
        default=DEFAULT_SOURCE,
        help=f"Directory with metadata.json and <id>.json (default: {DEFAULT_SOURCE}).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help=f"Output directory (default: {DEFAULT_OUTPUT}).",
    )
    arguments = parser.parse_args(argv)

    if not arguments.all and not arguments.translation:
        parser.error("provide a locale id or use --all")

    try:
        if arguments.all:
            packages = [
                build_package(
                    translation_id,
                    arguments.source_root,
                    arguments.output,
                )
                for translation_id in _translation_ids(
                    arguments.source_root
                )
            ]
        else:
            packages = [
                build_package(
                    arguments.translation,
                    arguments.source_root,
                    arguments.output,
                )
            ]
    except (TranslationPackageError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    for package in packages:
        print(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
