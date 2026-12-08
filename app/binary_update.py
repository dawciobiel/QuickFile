# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Stage and apply a downloaded PyInstaller archive.

The update dialog downloads and verifies the platform archive. This module
unpacks it next to the running installation, validates every archive member
and copies the current installation there as a backup. After the user agrees
to restart, a detached helper waits for QuickFile to exit, swaps the install
and payload directories and starts the new build. Any failure restores the
previous installation.

Only a directory named ``QuickFile`` (Linux/Windows) or ``QuickFile.app``
(macOS) can be replaced. A renamed directory, a one-file build or a copy
without write permission is reported instead of guessed at.

Specification: ``docs/architecture/update-check.md``.
"""

import json
import os
import platform
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import psutil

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

STAGED_MANIFEST_NAME = "staged.json"
APPLY_LOG_NAME = "apply-error.txt"
APPLY_UPDATE_ARGUMENT = "--apply-quickfile-update"
PARENT_PID_ARGUMENT = "--quickfile-update-pid"
PARENT_START_ARGUMENT = "--quickfile-update-start"
WORKING_DIRECTORY_ARGUMENT = "--quickfile-update-cwd"

STALE_STAGING_SECONDS = 24 * 60 * 60
RENAME_RETRY_ATTEMPTS = 100
RENAME_RETRY_DELAY = 0.1
HELPER_EXIT_TIMEOUT_SECONDS = 300.0
HELPER_POLL_INTERVAL_SECONDS = 0.2

# Keep launched helpers alive for the lifetime of this process. A garbage
# collected ``Popen`` would otherwise complain about a running child.
_ACTIVE_HELPERS: List[object] = []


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
    system: str = "linux"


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

        staged = StagedBinaryUpdate(
            version=version,
            archive_path=archive,
            install_root=install_root,
            staging_root=staging_root,
            payload_root=payload_root,
            backup_root=backup_root,
            system=system_name,
        )
        _write_manifest(staged, state="staged")
        return staged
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


def _write_manifest(staged: StagedBinaryUpdate, *, state: str) -> None:
    _write_manifest_data(
        staged.staging_root,
        {
            "version": staged.version,
            "install_root": str(staged.install_root),
            "payload_root": str(staged.payload_root),
            "backup_root": str(staged.backup_root),
            "system": staged.system,
            "state": state,
        },
    )


def _write_manifest_data(staging_root: Path, data: dict) -> None:
    path = Path(staging_root) / STAGED_MANIFEST_NAME
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def _load_manifest(staging_root: Path) -> dict:
    path = Path(staging_root) / STAGED_MANIFEST_NAME
    if not path.is_file():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The staged update metadata is missing: {path}"
            ).format(path=path)
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The staged update metadata is invalid: {error}"
            ).format(error=error)
        ) from error
    if not isinstance(data, dict):
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The staged update metadata is invalid: {error}"
            ).format(error="expected an object")
        )
    for key in (
        "version",
        "install_root",
        "payload_root",
        "backup_root",
        "system",
    ):
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The staged update metadata is invalid: {error}",
                ).format(error=f"missing {key}")
            )
    return data


def _validated_manifest(staging_root: Path):
    staging = Path(staging_root).resolve()
    data = _load_manifest(staging)
    system = normalize_system(data["system"])
    expected = _root_name(system)
    try:
        install_root = Path(data["install_root"]).resolve()
        payload_root = Path(data["payload_root"]).resolve()
        backup_root = Path(data["backup_root"]).resolve()
    except OSError as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The staged update metadata is invalid: {error}"
            ).format(error=error)
        ) from error

    belongs = (
        install_root.name == expected
        and install_root.parent == staging.parent
        and not _is_relative_to(install_root, staging)
        and not _is_relative_to(staging, install_root)
        and payload_root.parent == staging / "payload"
        and payload_root.name == expected
        and backup_root == staging / "backup"
    )
    if not belongs:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The staged update does not belong to this installation: {path}",
            ).format(path=staging)
        )
    return data, system, install_root, payload_root, backup_root


def apply_staged_update(
    staging_root: os.PathLike,
    *,
    launcher=None,
    restart: bool = True,
    working_directory: Optional[os.PathLike] = None,
    retry_attempts: int = RENAME_RETRY_ATTEMPTS,
    retry_delay: float = RENAME_RETRY_DELAY,
    sleep=time.sleep,
) -> Path:
    """Swap the staged payload with the current installation and restart it.

    The install and payload directories are siblings, so both moves are
    renames on the same filesystem. If anything fails, the previous directory
    is moved back. The staging directory and its backup are kept; cleanup
    happens after the new copy has started.
    """
    staging = Path(staging_root)
    if not staging.is_dir():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "The staged update metadata is missing: {path}"
            ).format(path=staging / STAGED_MANIFEST_NAME)
        )

    data, system, install_root, payload_root, backup_root = (
        _validated_manifest(staging)
    )
    _check_payload(payload_root, system)

    previous = staging / "previous"
    if previous.exists():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate", "An update is already being applied: {path}"
            ).format(path=previous)
        )

    try:
        _move_with_retry(
            install_root,
            previous,
            attempts=retry_attempts,
            delay=retry_delay,
            sleep=sleep,
        )
    except OSError as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "Cannot move the current installation aside: {error}",
            ).format(error=error)
        ) from error

    try:
        _move_with_retry(
            payload_root,
            install_root,
            attempts=retry_attempts,
            delay=retry_delay,
            sleep=sleep,
        )
        _check_payload(install_root, system)
    except BaseException as error:
        try:
            _move_with_retry(
                previous,
                install_root,
                attempts=retry_attempts,
                delay=retry_delay,
                sleep=sleep,
            )
        except OSError as restore_error:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "Cannot move the new files into place: {error}; the "
                    "current installation could not be restored: {restore}",
                ).format(error=error, restore=restore_error)
            ) from error
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "Cannot move the new files into place: {error}",
            ).format(error=error)
        ) from error

    executable = install_root / _executable_path(system)
    _set_mode(executable, executable.stat().st_mode | stat.S_IXUSR)
    _write_manifest_data(staging, {**data, "state": "applied"})

    if restart:
        if launcher is None:

            def launch(executable_path, system_name, root):
                _launch_application(
                    executable_path, system_name, root, working_directory
                )

        else:
            launch = launcher

        try:
            launch(executable, system, install_root)
        except Exception as error:
            try:
                _move_with_retry(
                    install_root,
                    payload_root,
                    attempts=retry_attempts,
                    delay=retry_delay,
                    sleep=sleep,
                )
                _move_with_retry(
                    previous,
                    install_root,
                    attempts=retry_attempts,
                    delay=retry_delay,
                    sleep=sleep,
                )
                _write_manifest_data(staging, {**data, "state": "staged"})
            except OSError as restore_error:
                raise BinaryUpdateError(
                    translation_manager.translate(
                        "BinaryUpdate",
                        "The updated QuickFile could not be started: {error}; "
                        "the current installation could not be restored: "
                        "{restore}",
                    ).format(error=error, restore=restore_error)
                ) from error
            try:
                launch(
                    install_root / _executable_path(system),
                    system,
                    install_root,
                )
            except Exception:
                pass
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The updated QuickFile could not be started: {error}",
                ).format(error=error)
            ) from error

    shutil.rmtree(previous, ignore_errors=True)
    return executable


def _move_with_retry(
    source: Path,
    target: Path,
    *,
    attempts: int,
    delay: float,
    sleep,
) -> None:
    """Rename a directory, retrying while Windows releases file handles."""
    remaining = max(1, attempts)
    while True:
        try:
            os.replace(str(source), str(target))
            return
        except OSError:
            remaining -= 1
            if remaining <= 0:
                raise
            sleep(delay)


def _launch_application(
    executable: Path,
    system: str,
    install_root: Path,
    working_directory: Optional[os.PathLike] = None,
) -> None:
    """Start the updated QuickFile as a detached process."""
    common = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if system == "macos":
        opener = shutil.which("open")
        if opener:
            subprocess.Popen(
                [opener, "-n", str(install_root)],
                start_new_session=True,
                **common,
            )
            return

    cwd = install_root.parent
    if working_directory is not None and Path(working_directory).is_dir():
        cwd = Path(working_directory)
    kwargs = dict(common)
    kwargs["cwd"] = str(cwd)
    if system == "windows":
        kwargs["creationflags"] = getattr(
            subprocess, "DETACHED_PROCESS", 0
        ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([str(executable)], **kwargs)


def launch_apply_helper(
    staged: StagedBinaryUpdate,
    *,
    popen=None,
    parent_pid: Optional[int] = None,
    parent_start_time: Optional[float] = None,
    working_directory: Optional[os.PathLike] = None,
) -> object:
    """Start the backup copy in apply mode and let it wait for this process."""
    system = normalize_system(staged.system)
    helper = staged.backup_root / _executable_path(system)
    if not helper.is_file():
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The backup copy of QuickFile is missing: {path}",
            ).format(path=helper)
        )

    if parent_pid is None:
        parent_pid = os.getpid()
    if parent_start_time is None:
        parent_start_time = _process_create_time(parent_pid)
    if working_directory is None:
        working_directory = os.getcwd()

    arguments = [
        str(helper),
        APPLY_UPDATE_ARGUMENT,
        str(staged.staging_root),
        PARENT_PID_ARGUMENT,
        str(int(parent_pid)),
    ]
    if parent_start_time is not None:
        arguments.extend(
            [PARENT_START_ARGUMENT, repr(float(parent_start_time))]
        )
    if working_directory:
        arguments.extend([WORKING_DIRECTORY_ARGUMENT, str(working_directory)])

    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        # Windows locks a process's current directory. Keep the helper out of
        # the install root so that directory can be renamed.
        "cwd": str(staged.staging_root),
    }
    if system == "windows":
        kwargs["creationflags"] = getattr(
            subprocess, "DETACHED_PROCESS", 0
        ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True

    factory = popen or subprocess.Popen
    try:
        process = factory(arguments, **kwargs)
    except OSError as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "Cannot start the QuickFile update helper: {error}",
            ).format(error=error)
        ) from error
    _ACTIVE_HELPERS.append(process)
    return process


def _process_create_time(pid: int) -> Optional[float]:
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def wait_for_process_exit(
    pid: int,
    create_time: Optional[float] = None,
    *,
    timeout: float = HELPER_EXIT_TIMEOUT_SECONDS,
    interval: float = HELPER_POLL_INTERVAL_SECONDS,
    process_factory=None,
    sleep=time.sleep,
    clock=time.monotonic,
) -> None:
    """Block until ``pid`` exits, ignoring a recycled or zombie process."""
    factory = process_factory or psutil.Process
    deadline = clock() + timeout
    while True:
        try:
            process = factory(pid)
            if (
                create_time is not None
                and abs(process.create_time() - create_time) > 1.0
            ):
                return
            if process.status() == psutil.STATUS_ZOMBIE:
                return
        except psutil.NoSuchProcess:
            return
        except psutil.AccessDenied:
            pass
        except psutil.Error:
            return

        if clock() >= deadline:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "Timed out waiting for the current QuickFile to exit.",
                )
            )
        sleep(interval)


def _parse_apply_argv(argv: Sequence[str]):
    try:
        index = list(argv).index(APPLY_UPDATE_ARGUMENT)
    except ValueError as error:
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update helper did not receive a staging directory.",
            )
        ) from error
    if index + 1 >= len(argv):
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update helper did not receive a staging directory.",
            )
        )

    staging_root = Path(argv[index + 1])
    options = list(argv[index + 2 :])
    pid_value = _option_value(options, PARENT_PID_ARGUMENT)
    start_value = _option_value(options, PARENT_START_ARGUMENT)
    working_directory = _option_value(options, WORKING_DIRECTORY_ARGUMENT)

    parent_pid = None
    if pid_value is not None:
        try:
            parent_pid = int(pid_value)
        except ValueError as error:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update helper process id is invalid: {value}",
                ).format(value=pid_value)
            ) from error

    parent_start_time = None
    if start_value is not None:
        try:
            parent_start_time = float(start_value)
        except ValueError as error:
            raise BinaryUpdateError(
                translation_manager.translate(
                    "BinaryUpdate",
                    "The update helper start time is invalid: {value}",
                ).format(value=start_value)
            ) from error

    return (
        staging_root,
        parent_pid,
        parent_start_time,
        Path(working_directory) if working_directory else None,
    )


def _option_value(argv: Sequence[str], option: str) -> Optional[str]:
    try:
        index = list(argv).index(option)
    except ValueError:
        return None
    if index + 1 >= len(argv):
        raise BinaryUpdateError(
            translation_manager.translate(
                "BinaryUpdate",
                "The update helper is missing the value for {option}.",
            ).format(option=option)
        )
    return argv[index + 1]


def run_apply_command(
    argv: Sequence[str],
    *,
    wait_for_exit=None,
    apply=None,
    notify=None,
) -> int:
    """Entry point for the helper process started with an apply argument."""
    staging_root = None
    try:
        staging_root, parent_pid, parent_start_time, working_directory = (
            _parse_apply_argv(argv)
        )
        if parent_pid is not None:
            (wait_for_exit or wait_for_process_exit)(
                parent_pid, parent_start_time
            )
        (apply or apply_staged_update)(
            staging_root, working_directory=working_directory
        )
        return 0
    except Exception as error:
        message = translation_manager.translate(
            "BinaryUpdate", "The update could not be applied: {error}"
        ).format(error=error)
        if staging_root is not None:
            _write_apply_log(staging_root, message)
        (notify or _notify_apply_failure)(message)
        return 1


def _write_apply_log(staging_root: Path, message: str) -> None:
    try:
        Path(staging_root, APPLY_LOG_NAME).write_text(
            message + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def _notify_apply_failure(message: str) -> None:
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return
    app = QApplication.instance()
    created = app is None
    if created:
        app = QApplication([])
    try:
        QMessageBox.critical(
            None,
            translation_manager.translate("BinaryUpdate", "Update failed"),
            message,
        )
    finally:
        if created:
            app.quit()


def cleanup_staged_updates(
    install_root: Optional[os.PathLike] = None,
    *,
    parent: Optional[os.PathLike] = None,
    stale_after: float = STALE_STAGING_SECONDS,
    now: Optional[float] = None,
) -> List[Path]:
    """Remove applied and abandoned staging directories.

    A directory with the ``staged`` state is left alone: the user may still
    want to apply it manually. A directory without readable metadata is only
    removed after ``stale_after`` seconds so a staging build in progress is
    not deleted by a second instance.
    """
    if parent is None:
        if install_root is None:
            install_root = binary_install_root()
        parent_path = Path(install_root).resolve().parent
    else:
        parent_path = Path(parent).resolve()

    current = time.time() if now is None else now
    removed = []
    for entry in sorted(parent_path.glob(".quickfile-update-*")):
        if entry.is_symlink() or not entry.is_dir():
            continue
        state = _staging_state(entry)
        if state == "staged":
            continue
        if state is None:
            try:
                age = current - entry.stat().st_mtime
            except OSError:
                continue
            if age < stale_after:
                continue
        try:
            shutil.rmtree(entry)
        except OSError:
            continue
        removed.append(entry)
    return removed


def _staging_state(staging_root: Path) -> Optional[str]:
    path = Path(staging_root) / STAGED_MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "invalid"
    if not isinstance(data, dict):
        return "invalid"
    state = data.get("state")
    return state if isinstance(state, str) else "invalid"
