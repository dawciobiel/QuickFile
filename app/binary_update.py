# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Stage a downloaded PyInstaller archive for a later in-place update.

The update dialog downloads and verifies the platform archive. This module
unpacks it next to the running installation, validates every archive member
and copies the current installation there as a backup. It never replaces the
running files: applying the staged payload is a later stage.

Only a directory named ``QuickFile`` (Linux/Windows) or ``QuickFile.app``
(macOS) can be replaced. A renamed directory, a one-file build or a copy
without write permission is reported instead of guessed at.

Specification: ``docs/architecture/update-check.md``.
"""

import os
import platform
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from app.release_assets import normalize_system
from app.translation_manager import translation_manager

MAX_ARCHIVE_ENTRIES = 50_000
MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
READ_CHUNK_SIZE = 1024 * 1024

MACOS_ROOT_NAME = "QuickFile.app"
DEFAULT_ROOT_NAME = "QuickFile"
MACOS_EXECUTABLE = Path("Contents") / "MacOS" / "QuickFile"
LINUX_EXECUTABLE = Path("QuickFile")
WINDOWS_EXECUTABLE = Path("QuickFile.exe")


class BinaryUpdateError(Exception):
    """Raised when a binary update cannot be staged safely."""


@dataclass(frozen=True)
class StagedBinaryUpdate:
    version: str
    archive_path: Path
    install_root: Path
    staging_root: Path
    payload_root: Path
    backup_root: Path


def binary_install_root(
    *,
    executable: Optional[os.PathLike] = None,
    frozen: Optional[bool] = None,
) -> Path:
    """Return the directory or ``.app`` bundle that contains QuickFile."""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "This copy is not a standalone QuickFile build."
            )
        )

    path = Path(executable or sys.executable).resolve()
    if not path.is_file():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The running executable was not found: {path}"
            ).format(path=path)
        )

    if _is_macos_executable(path):
        root = path.parent.parent.parent
    else:
        root = path.parent

    if not root.is_dir():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The current installation directory was not found: {path}",
            ).format(path=root)
        )
    return root


def stage_binary_update(
    archive_path: os.PathLike,
    version: str,
    *,
    install_root: Optional[os.PathLike] = None,
    system: Optional[str] = None,
    staging_parent: Optional[os.PathLike] = None,
    executable: Optional[os.PathLike] = None,
) -> StagedBinaryUpdate:
    """Validate ``archive_path``, unpack it and back up the current install."""
    system_name = normalize_system(system or platform.system())
    archive = Path(archive_path)
    if not archive.is_file():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The update archive was not found: {path}"
            ).format(path=archive)
        )

    if install_root is None:
        install_root = binary_install_root(executable=executable)
    else:
        install_root = Path(install_root).resolve()
        if not install_root.is_dir():
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The current installation directory was not found: {path}",
                ).format(path=install_root)
            )

    expected_root_name = _root_name(system_name)
    if install_root.name != expected_root_name:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The current installation is not the expected {name} directory: {path}",
            ).format(name=expected_root_name, path=install_root)
        )

    parent = Path(staging_parent or install_root.parent).resolve()
    if _is_relative_to(parent, install_root):
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The staging directory cannot be inside the current installation.",
            )
        )

    try:
        staging_root = Path(
            tempfile.mkdtemp(
                prefix=f".quickfile-update-{_safe_version(version)}-",
                dir=str(parent),
            )
        )
    except OSError as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "Cannot create the staging directory in {path}: {error}",
            ).format(path=parent, error=error)
        ) from error

    try:
        payload_dir = staging_root / "payload"
        payload_dir.mkdir()
        _extract_archive(archive, payload_dir)
        payload_root = _find_payload_root(payload_dir, expected_root_name)
        _check_payload(payload_root, system_name)

        backup_root = staging_root / "backup"
        try:
            shutil.copytree(install_root, backup_root, symlinks=True)
        except OSError as error:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "Cannot copy the current installation to the backup: {error}",
                ).format(error=error)
            ) from error

        return StagedBinaryUpdate(
            version=version,
            archive_path=archive,
            install_root=install_root,
            staging_root=staging_root,
            payload_root=payload_root,
            backup_root=backup_root,
        )
    except BaseException:
        shutil.rmtree(staging_root, ignore_errors=True)
        raise


def _is_macos_executable(path: Path) -> bool:
    return (
        path.parent.name == "MacOS"
        and path.parent.parent.name == "Contents"
        and path.parent.parent.parent.suffix == ".app"
    )


def _root_name(system: str) -> str:
    return MACOS_ROOT_NAME if system == "macos" else DEFAULT_ROOT_NAME


def _executable_path(system: str) -> Path:
    if system == "macos":
        return MACOS_EXECUTABLE
    if system == "windows":
        return WINDOWS_EXECUTABLE
    return LINUX_EXECUTABLE


def _safe_version(version: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", version) or "unknown"


def _is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.relative_to(other)
    except ValueError:
        return False
    return True


def _find_payload_root(destination: Path, expected_name: str) -> Path:
    entries = sorted(destination.iterdir(), key=lambda entry: entry.name)
    if len(entries) != 1:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update archive must contain exactly one top-level directory.",
            )
        )

    root = entries[0]
    if root.is_symlink() or not root.is_dir():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update archive must contain a top-level directory.",
            )
        )
    if root.name != expected_name:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update archive does not contain the expected {name} directory.",
            ).format(name=expected_name)
        )
    return root


def _check_payload(payload_root: Path, system: str) -> None:
    executable = payload_root / _executable_path(system)
    if not executable.is_file() or executable.is_symlink():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update executable is missing from the unpacked update: {path}",
            ).format(path=executable)
        )
    if system != "windows" and not executable.stat().st_mode & stat.S_IXUSR:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update executable is not executable: {path}",
            ).format(path=executable)
        )


def _extract_archive(archive: Path, destination: Path) -> None:
    lowered = archive.name.lower()
    if lowered.endswith(".zip"):
        _extract_zip(archive, destination)
    elif lowered.endswith(".tar.gz") or lowered.endswith(".tgz"):
        _extract_tar(archive, destination)
    else:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "Unsupported update archive format: {name}",
            ).format(name=archive.name)
        )


def _extract_tar(archive_path: Path, destination: Path) -> None:
    try:
        archive = tarfile.open(archive_path, "r:gz")
    except (tarfile.TarError, OSError) as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update archive is not a readable tar archive: {error}",
            ).format(error=error)
        ) from error

    with archive:
        members = _read_tar_members(archive)
        _validate_tar_members(members)
        _write_tar_members(archive, members, destination)


def _read_tar_members(archive: tarfile.TarFile) -> List[tarfile.TarInfo]:
    members = []
    for member in archive:
        members.append(member)
        if len(members) > MAX_ARCHIVE_ENTRIES:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate", "The update archive has too many entries."
                )
            )
    return members


def _validate_tar_members(members: Sequence[tarfile.TarInfo]) -> None:
    seen = set()
    total = 0
    for member in members:
        parts = _safe_parts(member.name)
        if not parts:
            continue
        key = tuple(parts)
        if key in seen:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update archive contains a duplicate path: {name!r}",
                ).format(name=member.name)
            )
        seen.add(key)

        if member.isdir():
            continue
        if member.isreg():
            total += member.size
            if total > MAX_EXTRACTED_BYTES:
                raise BinaryUpdateError(
                    translation_manager.translate(
                        "BinaryUpdate",
                        "The update archive is too large to unpack.",
                    )
                )
        elif member.issym():
            _validate_symlink(parts, member.linkname)
        elif member.islnk():
            _validate_hardlink(parts, member.linkname)
        else:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update archive contains an unsupported entry type: {name!r}",
                ).format(name=member.name)
            )


def _write_tar_members(
    archive: tarfile.TarFile,
    members: Sequence[tarfile.TarInfo],
    destination: Path,
) -> None:
    directories: List[Tuple[Path, int]] = []
    symlinks: List[Tuple[Path, str]] = []
    hardlinks: List[Tuple[Path, Path]] = []

    # Create real files and directories first, then links. A link can never be
    # used as a parent directory for another entry, even in a hostile archive.
    for member in members:
        parts = _safe_parts(member.name)
        if not parts:
            continue
        target = destination.joinpath(*parts)

        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            directories.append((target, member.mode))
        elif member.isreg():
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise BinaryUpdateError(
                    translation_manager.translate(
                        "BinaryUpdate",
                        "The update archive is missing the content of {name!r}",
                    ).format(name=member.name)
                )
            with source, open(target, "wb") as output:
                _copy_limited(source, output, member.size)
            _set_mode(target, member.mode)
        elif member.issym():
            symlinks.append((target, member.linkname))
        elif member.islnk():
            target_parts = _safe_parts(member.linkname)
            hardlinks.append(
                (target, destination.joinpath(*target_parts))
            )

    for target, linkname in symlinks:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(linkname, target)

    for target, source in hardlinks:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(source, target)

    for target, mode in directories:
        _set_mode(target, mode, default=0o755)


def _extract_zip(archive_path: Path, destination: Path) -> None:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update archive is not a readable zip archive: {error}",
            ).format(error=error)
        ) from error

    with archive:
        entries = _validate_zip_members(archive)
        for kind, info, parts in entries:
            target = destination.joinpath(*parts)
            if kind == "directory":
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as output:
                _copy_limited(source, output, info.file_size)
            _set_mode(target, info.external_attr >> 16)


def _validate_zip_members(
    archive: zipfile.ZipFile,
) -> List[Tuple[str, zipfile.ZipInfo, Tuple[str, ...]]]:
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The update archive has too many entries."
            )
        )

    entries = []
    seen = set()
    total = 0
    for info in infos:
        parts = _safe_parts(info.filename)
        if not parts:
            continue
        key = tuple(parts)
        if key in seen:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update archive contains a duplicate path: {name!r}",
                ).format(name=info.filename)
            )
        seen.add(key)

        mode = info.external_attr >> 16
        if mode and stat.S_ISLNK(mode):
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update archive contains a symlink ({name}); symlinks are not allowed here.",
                ).format(name=info.filename)
            )

        if info.is_dir():
            entries.append(("directory", info, parts))
            continue

        total += info.file_size
        if total > MAX_EXTRACTED_BYTES:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update archive is too large to unpack.",
                )
            )
        entries.append(("file", info, parts))
    return entries


def _safe_parts(name: str) -> Tuple[str, ...]:
    """Return safe relative path components or reject the member."""
    if not name or "\x00" in name:
        raise _invalid_path(name)
    if "\\" in name:
        raise _invalid_path(name)
    if name.startswith("/"):
        raise _outside_path(name)

    parts = tuple(part for part in name.split("/") if part not in ("", "."))
    if not parts:
        return ()
    if ".." in parts:
        raise _outside_path(name)
    if ":" in parts[0]:
        raise _invalid_path(name)
    return parts


def _validate_symlink(parts: Sequence[str], target: str) -> None:
    if not target or "\x00" in target:
        raise _invalid_path(target)
    if target.startswith("/") or "\\" in target or ":" in target.split("/")[0]:
        raise _outside_path(target)

    joined = posixpath.normpath(
        posixpath.join(posixpath.dirname("/".join(parts)), target)
    )
    root = parts[0]
    if joined != root and not joined.startswith(root + "/"):
        raise _outside_path(target)


def _validate_hardlink(parts: Sequence[str], target: str) -> None:
    target_parts = _safe_parts(target)
    if not target_parts or target_parts[0] != parts[0]:
        raise _outside_path(target)


def _invalid_path(name: str) -> BinaryUpdateError:
    return BinaryUpdateError(
        translation_manager.translate(
            "BinaryUpdate",
            "The update archive contains an invalid path: {name!r}",
        ).format(name=name)
    )


def _outside_path(name: str) -> BinaryUpdateError:
    return BinaryUpdateError(
        translation_manager.translate(
            "BinaryUpdate",
            "The update archive contains a path outside the staging directory: {name!r}",
        ).format(name=name)
    )


def _copy_limited(source, output, size: int) -> None:
    remaining = size
    while remaining > 0:
        chunk = source.read(min(READ_CHUNK_SIZE, remaining))
        if not chunk:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate", "The update archive is truncated."
                )
            )
        output.write(chunk)
        remaining -= len(chunk)


def _set_mode(path: Path, mode: int, default: int = 0o644) -> None:
    os.chmod(path, stat.S_IMODE(mode) or default)
