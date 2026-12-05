# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Build installable icon and image packages.

A package is a zip containing ``metadata.json`` and the payload files, exactly
the layout ``app.resource_installer`` accepts. The build ends by installing its
own output, so a package the installer would refuse never reaches a release.

Output is deterministic: sorted entries, fixed timestamps and deflate, so two
builds of the same source are byte-identical.

Specification: ``docs/architecture/resources.md``.
"""

import argparse
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.resource_installer import (  # noqa: E402
    METADATA_NAME,
    RESOURCE_ID_PATTERN,
    VERSION_PATTERN,
    ResourceInstallationError,
    install,
)
from utils.resource_path import RESOURCE_FAMILIES  # noqa: E402

FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
DEFAULT_SOURCE = os.path.join(PROJECT_ROOT, "resources")
DEFAULT_OUTPUT = os.path.join(PROJECT_ROOT, "dist", "resources")
BUNDLED_METADATA_NAME = "resource-packages.json"
IGNORED_DIRECTORIES = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)


class ResourcePackageError(Exception):
    """Raised when a resource family cannot be turned into a package."""


def build_package(
    resource_id: str,
    source_root: Optional[str] = None,
    output_dir: Optional[str] = None,
) -> Path:
    """Build and verify the package for one resource family."""
    source_root = os.path.abspath(source_root or DEFAULT_SOURCE)
    if (
        not RESOURCE_ID_PATTERN.match(resource_id)
        or resource_id not in RESOURCE_FAMILIES
    ):
        raise ResourcePackageError(
            f"{resource_id!r} is not an updatable resource family."
        )

    metadata = _read_metadata(source_root)
    info = metadata.get(resource_id)
    if not isinstance(info, dict):
        raise ResourcePackageError(
            f"{BUNDLED_METADATA_NAME} does not describe {resource_id}."
        )

    version = info.get("version")
    if not isinstance(version, str) or not VERSION_PATTERN.match(version):
        raise ResourcePackageError(
            f"Invalid version {version!r} for {resource_id}."
        )

    source_path = os.path.join(source_root, resource_id)
    if not os.path.isdir(source_path):
        raise ResourcePackageError(
            f"Resource directory not found: {source_path}"
        )

    payload = _collect_files(source_path)
    if not payload:
        raise ResourcePackageError(
            f"Resource directory {source_path} has no files."
        )

    metadata_document = {"id": resource_id, "version": version}
    name = info.get("name")
    if isinstance(name, str) and name.strip():
        metadata_document["name"] = name.strip()

    destination = os.path.abspath(output_dir or DEFAULT_OUTPUT)
    os.makedirs(destination, exist_ok=True)
    package_path = (
        Path(destination) / f"{resource_id}-{version}.zip"
    )

    _write_archive(package_path, metadata_document, payload)
    _verify_package(package_path, resource_id, version)
    return package_path


def _read_metadata(source_root: str) -> dict:
    path = os.path.join(source_root, BUNDLED_METADATA_NAME)
    try:
        with open(path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise ResourcePackageError(
            f"Cannot read {path}: {error}"
        ) from error
    if not isinstance(metadata, dict):
        raise ResourcePackageError(
            f"{path} must contain an object."
        )
    return metadata


def _collect_files(source_path: str) -> Dict[str, bytes]:
    files: Dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(source_path):
        dirnames[:] = sorted(
            name for name in dirnames if name not in IGNORED_DIRECTORIES
        )
        for filename in sorted(filenames):
            if filename.endswith(IGNORED_SUFFIXES):
                continue
            full = os.path.join(dirpath, filename)
            if os.path.islink(full):
                raise ResourcePackageError(
                    f"Resource source contains a symlink: {full}"
                )
            relative = Path(
                os.path.relpath(full, source_path)
            ).as_posix()
            if relative == METADATA_NAME:
                raise ResourcePackageError(
                    f"Resource source must not contain {METADATA_NAME}."
                )
            with open(full, "rb") as handle:
                files[relative] = handle.read()
    return files


def _write_archive(
    package_path: Path, metadata: dict, payload: Dict[str, bytes]
) -> None:
    entries = {METADATA_NAME: _render(metadata)}
    entries.update(payload)
    with zipfile.ZipFile(
        package_path, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, entries[name])


def _render(document: dict) -> bytes:
    return (
        json.dumps(
            document,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")


def _verify_package(
    package_path: Path, resource_id: str, version: str
) -> None:
    """Install the package into a scratch directory, like a user would."""
    with tempfile.TemporaryDirectory() as scratch:
        try:
            installed = install(
                package_path,
                dest=os.path.join(scratch, "resources"),
            )
        except ResourceInstallationError as error:
            raise ResourcePackageError(
                f"{package_path.name} failed installer validation: {error}"
            ) from error

        if (
            installed.resource_id != resource_id
            or installed.version != version
        ):
            raise ResourcePackageError(
                f"{package_path.name} installed as "
                f"{installed.resource_id} {installed.version}."
            )


def _resource_ids(source_root: str) -> List[str]:
    metadata = _read_metadata(source_root)
    return sorted(
        key
        for key, info in metadata.items()
        if key in RESOURCE_FAMILIES and isinstance(info, dict)
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/build_resource_package.py",
        description="Build installable packages for QuickFile icons and images.",
    )
    parser.add_argument(
        "resource",
        nargs="?",
        help="Resource family to package, for example icons.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Package every family listed in resource-packages.json.",
    )
    parser.add_argument(
        "--source-root",
        default=DEFAULT_SOURCE,
        help=(
            "Directory with resource-packages.json and <id>/ "
            f"(default: {DEFAULT_SOURCE})."
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        help=f"Output directory (default: {DEFAULT_OUTPUT}).",
    )
    arguments = parser.parse_args(argv)

    if not arguments.all and not arguments.resource:
        parser.error("provide a resource id or use --all")

    try:
        if arguments.all:
            packages = [
                build_package(
                    resource_id,
                    arguments.source_root,
                    arguments.output,
                )
                for resource_id in _resource_ids(arguments.source_root)
            ]
        else:
            packages = [
                build_package(
                    arguments.resource,
                    arguments.source_root,
                    arguments.output,
                )
            ]
    except (ResourcePackageError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    for package in packages:
        print(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
