# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Wrap a PyInstaller build in a deterministic release archive.

Linux and Windows builds are placed under a top-level ``QuickFile`` directory;
the macOS build keeps its complete ``QuickFile.app`` bundle. Archives preserve
the executable bit, so a downloaded release can be unpacked and started
without a separate installation step.

Specification: ``BUILDING.md``.
"""

import argparse
import gzip
import os
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from __version__ import __version__

ARCHIVE_PREFIX = "QuickFile"
LINUX_EXECUTABLE = "QuickFile"
WINDOWS_EXECUTABLE = "QuickFile.exe"
MACOS_EXECUTABLE = Path("Contents") / "MacOS" / "QuickFile"

_SYSTEM_NAMES = {
    "darwin": "macos",
    "linux": "linux",
    "win32": "windows",
    "windows": "windows",
}
_MACHINE_NAMES = {
    "amd64": "x86_64",
    "arm64": "aarch64",
    "i686": "i686",
    "x64": "x86_64",
    "x86_64": "x86_64",
    "aarch64": "aarch64",
}


class ArchiveError(Exception):
    """Raised when a build cannot be archived."""


def normalize_system(system: str) -> str:
    """Return a short, stable platform name for file names."""
    return _SYSTEM_NAMES.get(system.strip().lower(), system.strip().lower())


def normalize_machine(machine: str) -> str:
    """Return a normalised CPU name for file names."""
    value = machine.strip().lower()
    return _MACHINE_NAMES.get(value, value)


def archive_name(
    version: str,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    """Return the release asset name for a binary build."""
    system = normalize_system(system or platform.system())
    machine = normalize_machine(machine or platform.machine())
    extension = ".zip" if system == "windows" else ".tar.gz"
    return f"{ARCHIVE_PREFIX}-{version}-{system}-{machine}{extension}"


def _iter_entries(root: Path) -> Iterator[Tuple[Path, str]]:
    """Yield every path below ``root`` in a stable order."""
    for directory, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        base = Path(directory)
        for name in dirnames:
            path = base / name
            yield path, path.relative_to(root).as_posix()
        for name in filenames:
            path = base / name
            yield path, path.relative_to(root).as_posix()


def _normalise(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """Remove values that would make two builds produce different bytes."""
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.pax_headers = {}
    return info


def _resolve_source(
    source: Path, system: str
) -> Tuple[Path, str, Path]:
    """Return the directory to archive, its top-level name and executable."""
    if not source.is_dir():
        raise ArchiveError(f"Build directory not found: {source}")

    if system == "windows":
        executable = source / WINDOWS_EXECUTABLE
        prefix = ARCHIVE_PREFIX
    elif system == "macos":
        if source.suffix != ".app":
            applications = sorted(source.glob("*.app"))
            if len(applications) != 1:
                raise ArchiveError(
                    "macOS archive source must be one .app bundle or a "
                    f"directory containing exactly one: {source}"
                )
            source = applications[0]
        executable = source / MACOS_EXECUTABLE
        prefix = source.name
    else:
        executable = source / LINUX_EXECUTABLE
        prefix = ARCHIVE_PREFIX

    if not executable.is_file():
        raise ArchiveError(f"Build executable not found: {executable}")
    return source, prefix, executable


def _write_tar(source: Path, destination: Path, prefix: str) -> None:
    with open(destination, "wb") as raw:
        with gzip.GzipFile(
            filename="",
            mode="wb",
            fileobj=raw,
            mtime=0,
            compresslevel=9,
        ) as compressed:
            with tarfile.open(
                fileobj=compressed,
                mode="w",
                format=tarfile.PAX_FORMAT,
            ) as archive:
                root_info = tarfile.TarInfo(prefix)
                root_info.type = tarfile.DIRTYPE
                root_info.mode = 0o755
                archive.addfile(_normalise(root_info))

                for path, relative in _iter_entries(source):
                    info = archive.gettarinfo(
                        str(path), f"{prefix}/{relative}"
                    )
                    if info is None:
                        continue
                    _normalise(info)
                    if info.isreg():
                        with open(path, "rb") as handle:
                            archive.addfile(info, handle)
                    else:
                        archive.addfile(info)


def _zip_info(name: str, mode: int, directory: bool) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(
        name + ("/" if directory and not name.endswith("/") else ""),
        date_time=(1980, 1, 1, 0, 0, 0),
    )
    info.create_system = 3
    info.compress_type = (
        zipfile.ZIP_STORED if directory else zipfile.ZIP_DEFLATED
    )
    kind = stat.S_IFDIR if directory else stat.S_IFREG
    info.external_attr = ((kind | mode) & 0xFFFF) << 16
    if directory:
        info.external_attr |= 0x10
    return info


def _write_zip(source: Path, destination: Path, prefix: str) -> None:
    with zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        archive.writestr(_zip_info(prefix, 0o755, True), b"")
        for path, relative in _iter_entries(source):
            arcname = f"{prefix}/{relative}"
            directory = path.is_dir() and not path.is_symlink()
            mode = stat.S_IMODE(path.lstat().st_mode)
            if directory:
                archive.writestr(_zip_info(arcname, mode, True), b"")
            elif path.is_symlink():
                target = os.readlink(path)
                info = _zip_info(arcname, mode or 0o777, False)
                archive.writestr(info, target.encode("utf-8"))
            else:
                with open(path, "rb") as handle:
                    with archive.open(
                        _zip_info(arcname, mode, False), "w"
                    ) as member:
                        shutil.copyfileobj(handle, member)


def create_archive(
    source,
    output,
    version: str,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> Path:
    """Create a release archive for ``source`` and return its path."""
    system = normalize_system(system or platform.system())
    build, prefix, _executable = _resolve_source(Path(source), system)

    release_dir = Path(output)
    release_dir.mkdir(parents=True, exist_ok=True)
    destination = release_dir / archive_name(version, system, machine)
    if destination.exists():
        destination.unlink()

    suffix = ".zip" if system == "windows" else ".tar.gz"
    handle, temporary = tempfile.mkstemp(
        prefix=".quickfile-archive-", suffix=suffix, dir=release_dir
    )
    os.close(handle)
    temporary_path = Path(temporary)
    try:
        if system == "windows":
            _write_zip(build, temporary_path, prefix)
        else:
            _write_tar(build, temporary_path, prefix)
        os.replace(temporary_path, destination)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise
    os.chmod(destination, 0o644)
    return destination


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/package_builder/archive_binary.py",
        description="Create a release archive from a PyInstaller build.",
    )
    parser.add_argument(
        "--source",
        required=True,
        help="PyInstaller build directory, for example dist/QuickFile.",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Directory for the .tar.gz or .zip release asset.",
    )
    parser.add_argument(
        "--version", default=__version__, help="Version used in the name."
    )
    parser.add_argument(
        "--system", default=None, help="Platform name; detected by default."
    )
    parser.add_argument(
        "--machine", default=None, help="CPU name; detected by default."
    )
    arguments = parser.parse_args(argv)

    try:
        archive = create_archive(
            arguments.source,
            arguments.output,
            version=arguments.version,
            system=arguments.system,
            machine=arguments.machine,
        )
    except (ArchiveError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
