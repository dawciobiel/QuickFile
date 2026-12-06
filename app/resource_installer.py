# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Install a resource package into the user resource directory.

A package is a zip of one updatable family (``icons``, ``images`` or
``sounds``), or that directory itself. The archive is validated before anything
is moved into place: metadata, family id, every archive path and every payload
suffix. Reinstalling the same family replaces the previous version atomically,
which the update stage needs.

Specification: ``docs/architecture/resources.md``.
"""

import argparse
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from app.translation_manager import translation_manager
from utils.resource_path import (
    RESOURCE_FAMILIES,
    default_resources_dir,
    get_resource_path,
)

RESOURCE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
VERSION_PATTERN = re.compile(r"^\d+(\.\d+)*$")
ALLOWED_IMAGE_SUFFIXES = {
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".icns",
    ".bmp",
    ".webp",
}
ALLOWED_AUDIO_SUFFIXES = {
    ".wav",
    ".ogg",
    ".mp3",
    ".flac",
}
FAMILY_SUFFIXES = {
    "icons": ALLOWED_IMAGE_SUFFIXES,
    "images": ALLOWED_IMAGE_SUFFIXES,
    "sounds": ALLOWED_AUDIO_SUFFIXES,
}
METADATA_NAME = "metadata.json"
BUNDLED_METADATA_NAME = "resource-packages.json"
IGNORED_DIRECTORIES = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)


class ResourceInstallationError(Exception):
    """Raised when a resource package cannot be installed safely."""


@dataclass(frozen=True)
class ResourceMetadata:
    resource_id: str
    version: str
    name: Optional[str] = None


@dataclass(frozen=True)
class InstalledResource:
    resource_id: str
    version: str
    path: str


def install(
    source, dest: Optional[str] = None, expected: Optional[Tuple[str, str]] = None
) -> InstalledResource:
    """Install one resource package into ``dest``.

    ``expected`` is an optional ``(id, version)`` pair. When given, a package
    that contains another family is refused before it replaces anything; the
    updater uses this to keep the feed and the installed copy in sync.
    """
    source = os.fspath(source)
    destination_root = os.path.abspath(dest or default_resources_dir())

    if not os.path.exists(source):
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Resource package not found: {source}",
            ).format(source=source)
        )

    os.makedirs(destination_root, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".install-", dir=destination_root)
    try:
        package_root = _materialise(
            source, os.path.join(staging, "package")
        )
        metadata = validate_resource_directory(package_root)
        if expected is not None and (
            metadata.resource_id, metadata.version
        ) != tuple(expected):
            expected_id, expected_version = expected
            raise ResourceInstallationError(
                translation_manager.translate(
                    "ResourceInstaller",
                    "Package contains resource {resource_id} {version}, "
                    "expected {expected_id} {expected_version}.",
                ).format(
                    resource_id=metadata.resource_id,
                    version=metadata.version,
                    expected_id=expected_id,
                    expected_version=expected_version,
                )
            )
        target = os.path.join(destination_root, metadata.resource_id)
        _replace(package_root, target, destination_root)
        return InstalledResource(
            resource_id=metadata.resource_id,
            version=metadata.version,
            path=target,
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def read_resource_versions(directory: str) -> Dict[str, str]:
    """Return ``{id: version}`` for every readable installed family.

    Directories without valid metadata are skipped: a package from an older
    installation may be incomplete and must not break the discovery of the
    others.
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
        except ResourceInstallationError:
            continue

        resource_id = metadata.get("id")
        version = metadata.get("version")
        if (
            resource_id == name
            and isinstance(resource_id, str)
            and resource_id in RESOURCE_FAMILIES
            and isinstance(version, str)
            and VERSION_PATTERN.match(version)
        ):
            versions[resource_id] = version
    return versions


def remove_installed_resources(dest: Optional[str] = None) -> List[str]:
    """Delete installed family directories and return the removed ids.

    Only the whitelisted families inside the resource root are touched. Unknown
    directories, files and symlinks pointing outside are left alone: restoring
    the bundled resources must never remove user data.
    """
    root = os.path.abspath(dest or default_resources_dir())
    removed = []
    for resource_id in installed_resource_ids(root):
        path = os.path.join(root, resource_id)
        if os.path.islink(path):
            os.unlink(path)
        else:
            shutil.rmtree(path)
        removed.append(resource_id)
    return removed


def installed_resource_ids(dest: Optional[str] = None) -> List[str]:
    """Return family directories that exist, even if their metadata is broken."""
    root = os.path.abspath(dest or default_resources_dir())
    if not os.path.isdir(root):
        return []
    return [
        resource_id
        for resource_id in RESOURCE_FAMILIES
        if os.path.islink(os.path.join(root, resource_id))
        or os.path.isdir(os.path.join(root, resource_id))
    ]


def bundled_resource_versions(
    metadata_path: Optional[str] = None,
) -> Dict[str, str]:
    """Return ``{id: version}`` declared by the bundled resource metadata."""
    path = metadata_path or get_resource_path(BUNDLED_METADATA_NAME)
    try:
        with open(path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        logging.error(
            f"Cannot read bundled resource metadata {path}: {error}"
        )
        return {}
    if not isinstance(metadata, dict):
        logging.error(
            f"Bundled resource metadata {path} must contain an object."
        )
        return {}

    versions: Dict[str, str] = {}
    for resource_id, info in metadata.items():
        if resource_id not in RESOURCE_FAMILIES or not isinstance(info, dict):
            continue
        version = info.get("version")
        if isinstance(version, str) and VERSION_PATTERN.match(version):
            versions[resource_id] = version
    return versions


def effective_resource_versions(
    metadata_path: Optional[str] = None,
    user_dir: Optional[str] = None,
) -> Dict[str, str]:
    """Return the versions the application would use right now."""
    versions = bundled_resource_versions(metadata_path)
    versions.update(
        read_resource_versions(user_dir or default_resources_dir())
    )
    return versions


def validate_resource_directory(path: str) -> ResourceMetadata:
    """Validate a resource directory and return its metadata."""
    metadata = _read_metadata(path)
    resource_id = _require_string(metadata, "id")
    if not RESOURCE_ID_PATTERN.match(resource_id):
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Invalid resource id {id!r}; expected lowercase letters, "
                "digits and dashes.",
            ).format(id=resource_id)
        )
    if resource_id not in RESOURCE_FAMILIES:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "{id!r} is not an updatable resource family.",
            ).format(id=resource_id)
        )

    version = _require_string(metadata, "version")
    if not VERSION_PATTERN.match(version):
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Invalid resource version {version!r}; expected digits and dots.",
            ).format(version=version)
        )

    name = metadata.get("name")
    if name is not None:
        name = _require_string(metadata, "name")

    _validate_payload(path, resource_id)
    return ResourceMetadata(
        resource_id=resource_id,
        version=version,
        name=name,
    )


def _validate_payload(package_root: str, resource_id: str) -> None:
    allowed_suffixes = FAMILY_SUFFIXES[resource_id]
    count = 0
    for dirpath, dirnames, filenames in os.walk(package_root):
        keep = []
        for name in dirnames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                raise ResourceInstallationError(
                    translation_manager.translate(
                        "ResourceInstaller",
                        "Package contains a symlink ({name}); symlinks are "
                        "not allowed.",
                    ).format(name=os.path.relpath(full, package_root))
                )
            if name not in IGNORED_DIRECTORIES:
                keep.append(name)
        dirnames[:] = sorted(keep)

        for filename in sorted(filenames):
            if (
                dirpath == package_root
                and filename == METADATA_NAME
            ):
                continue
            if filename.endswith(IGNORED_SUFFIXES):
                continue

            full = os.path.join(dirpath, filename)
            relative = os.path.relpath(full, package_root)
            if os.path.islink(full):
                raise ResourceInstallationError(
                    translation_manager.translate(
                        "ResourceInstaller",
                        "Package contains a symlink ({name}); symlinks are "
                        "not allowed.",
                    ).format(name=relative)
                )
            suffix = os.path.splitext(filename)[1].lower()
            if suffix not in allowed_suffixes:
                raise ResourceInstallationError(
                    translation_manager.translate(
                        "ResourceInstaller",
                        "Package contains an unsupported file: {name!r}",
                    ).format(name=relative)
                )
            count += 1

    if count == 0:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package contains no resource files.",
            )
        )


def _materialise(source: str, target: str) -> str:
    if os.path.isdir(source):
        _copy_tree(source, target)
    else:
        _extract_archive(source, target)
    return _locate_resource_root(target)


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
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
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
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package contains a symlink ({name}); symlinks are not allowed.",
            ).format(name=info.filename)
        )


def _safe_relative_path(name: str) -> Optional[str]:
    """Reject escaping paths; return ``None`` for entries to skip."""
    if "\\" in name or ":" in name.split("/")[0]:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package contains an invalid path: {name!r}",
            ).format(name=name)
        )

    parts = name.split("/")
    if name.startswith("/") or ".." in parts:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package contains a path outside the resource directory: {name!r}",
            ).format(name=name)
        )

    parts = [part for part in parts if part not in ("", ".")]
    if not parts:
        return None
    if parts[0] in IGNORED_DIRECTORIES or parts[-1].endswith(IGNORED_SUFFIXES):
        return None
    return os.path.join(*parts)


def _locate_resource_root(base: str) -> str:
    roots = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [
            name for name in dirnames if name not in IGNORED_DIRECTORIES
        ]
        if METADATA_NAME in filenames:
            roots.append(dirpath)

    if len(roots) != 1:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package must contain exactly one metadata.json, found {count}.",
            ).format(count=len(roots))
        )

    root = roots[0]
    relative = os.path.relpath(root, base)
    if relative == ".":
        return root

    wrapper = relative.split(os.sep)
    if len(wrapper) != 1:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "metadata.json must be at the package root or in a single "
                "top-level directory.",
            )
        )

    extra = set(os.listdir(base)) - IGNORED_DIRECTORIES - {wrapper[0]}
    if extra:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "Package has entries outside the resource directory: {entries}",
            ).format(entries=", ".join(sorted(extra)))
        )
    return root


def _read_metadata(package_root: str) -> dict:
    metadata_path = os.path.join(package_root, METADATA_NAME)
    try:
        with open(metadata_path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller", "Cannot read metadata.json: {error}"
            ).format(error=error)
        )

    if not isinstance(metadata, dict):
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller", "metadata.json must contain an object."
            )
        )
    return metadata


def _require_string(metadata: dict, field: str) -> str:
    value = metadata.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ResourceInstallationError(
            translation_manager.translate(
                "ResourceInstaller",
                "metadata.json must define a non-empty {field}.",
            ).format(field=field)
        )
    return value.strip()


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
        prog="python -m app.resource_installer",
        description="Install a QuickFile resource package.",
    )
    parser.add_argument("package", help="Resource directory or zip package.")
    parser.add_argument(
        "--dest",
        default=None,
        help="Destination directory (default: ~/.config/QuickFile/resources).",
    )
    arguments = parser.parse_args(argv)

    try:
        installed = install(arguments.package, arguments.dest)
    except (ResourceInstallationError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(
        f"Installed resource {installed.resource_id} "
        f"{installed.version} to {installed.path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
