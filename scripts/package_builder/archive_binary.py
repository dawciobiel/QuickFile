# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Wrap a PyInstaller build in a deterministic release archive.

The archive keeps the executable bit and puts the whole build under a
``QuickFile`` directory, so a downloaded release can be unpacked and started
without a separate installation step.

Specification: ``BUILDING.md``.
"""

import argparse
import gzip
import os
import platform
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from __version__ import __version__

EXECUTABLE_NAME = "QuickFile"
ARCHIVE_PREFIX = "QuickFile"

_SYSTEM_NAMES = {
    "darwin": "macos",
    "linux": "linux",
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
    return f"{ARCHIVE_PREFIX}-{version}-{system}-{machine}.tar.gz"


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


def _write_archive(source: Path, destination: Path) -> None:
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
                root_info = tarfile.TarInfo(ARCHIVE_PREFIX)
                root_info.type = tarfile.DIRTYPE
                root_info.mode = 0o755
                archive.addfile(_normalise(root_info))

                for path, relative in _iter_entries(source):
                    info = archive.gettarinfo(
                        str(path), f"{ARCHIVE_PREFIX}/{relative}"
                    )
                    if info is None:
                        continue
                    _normalise(info)
                    if info.isreg():
                        with open(path, "rb") as handle:
                            archive.addfile(info, handle)
                    else:
                        archive.addfile(info)


def create_archive(
    source,
    output,
    version: str,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> Path:
    """Create a release archive for ``source`` and return its path."""
    build = Path(source)
    if not build.is_dir():
        raise ArchiveError(f"Build directory not found: {build}")

    executable = build / EXECUTABLE_NAME
    if not executable.is_file():
        raise ArchiveError(
            f"Build executable not found: {executable}"
        )

    release_dir = Path(output)
    release_dir.mkdir(parents=True, exist_ok=True)
    destination = release_dir / archive_name(version, system, machine)
    if destination.exists():
        destination.unlink()

    handle, temporary = tempfile.mkstemp(
        prefix=".quickfile-archive-", suffix=".tar.gz", dir=release_dir
    )
    os.close(handle)
    temporary_path = Path(temporary)
    try:
        _write_archive(build, temporary_path)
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
        help="Directory for the .tar.gz release asset.",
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
