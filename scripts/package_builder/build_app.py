# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Build a standalone QuickFile executable with PyInstaller.

The command is assembled here, separately from running it, so the data
directories and hidden imports a binary needs are covered by unit tests.

Specification: ``BUILDING.md`` and ``docs/developer_guide/environment.md``.
"""

import argparse
import os
import platform
import shlex
import subprocess
import sys
from typing import List, Optional

PROJECT_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
DEFAULT_NAME = "QuickFile"
DATA_DIRECTORIES = ("ui", "resources", "plugins")
HIDDEN_IMPORTS = (
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtSvg",
    "PyQt6.QtWidgets",
    "PyQt6.QtMultimedia",
    "PyQt6.uic",
    "shutil",
    "psutil",
    "send2trash",
    "webbrowser",
    "browser",
    "pygments",
    "pygments.lexers",
    "rarfile",
    "py7zr",
    "paramiko",
    # Imported by bundled plugins, which PyInstaller loads as data files and
    # therefore cannot discover through static analysis.
    "app.action_logger",
    "app.plugin_system.api",
    "utils.dialogs",
    "utils.encoding",
    "utils.icon_manager",
    "utils.win_paths",
)


class BuildError(Exception):
    """Raised when the binary cannot be configured."""


def platform_icon(
    project_root: str, system: Optional[str] = None
) -> Optional[str]:
    """Return the executable icon for the current platform, when supported."""
    system = system or platform.system()
    if system == "Windows":
        candidate = os.path.join(
            project_root, "resources", "icons", "app_icon.ico"
        )
    elif system == "Darwin":
        candidate = os.path.join(
            project_root, "resources", "icons", "app_icon.icns"
        )
    else:
        return None
    return candidate if os.path.exists(candidate) else None


def _data_argument(project_root: str, directory: str) -> str:
    source = os.path.join(project_root, directory)
    if not os.path.isdir(source):
        raise BuildError(
            f"Required data directory is missing: {source}"
        )
    return f"{source}{os.pathsep}{directory}"


def build_command(
    name: str = DEFAULT_NAME,
    project_root: Optional[str] = None,
    dist_dir: Optional[str] = None,
    work_dir: Optional[str] = None,
    onefile: bool = False,
    windowed: bool = True,
    system: Optional[str] = None,
) -> List[str]:
    """Return the PyInstaller command for a standalone build."""
    root = os.path.abspath(project_root or PROJECT_ROOT)
    main_script = os.path.join(root, "main.py")
    if not os.path.isfile(main_script):
        raise BuildError(f"Entry point not found: {main_script}")

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        f"--name={name}",
        "--onefile" if onefile else "--onedir",
        "--windowed" if windowed else "--console",
        f"--distpath={os.path.abspath(dist_dir or os.path.join(root, 'dist'))}",
        f"--workpath={os.path.abspath(work_dir or os.path.join(root, 'build'))}",
    ]
    for directory in DATA_DIRECTORIES:
        command.extend(["--add-data", _data_argument(root, directory)])
    command.extend(
        f"--hidden-import={module}" for module in HIDDEN_IMPORTS
    )

    icon = platform_icon(root, system=system)
    if icon:
        command.append(f"--icon={icon}")

    command.append(main_script)
    return command


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/package_builder/build_app.py",
        description="Build a standalone QuickFile executable with PyInstaller.",
    )
    parser.add_argument("--name", default=DEFAULT_NAME, help="Executable name.")
    parser.add_argument("--dist", default=None, help="Output directory.")
    parser.add_argument("--work", default=None, help="PyInstaller work directory.")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Build a single executable instead of a directory.",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="Keep a console window (useful for debugging).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the PyInstaller command without running it.",
    )
    arguments = parser.parse_args(argv)

    try:
        command = build_command(
            name=arguments.name,
            dist_dir=arguments.dist,
            work_dir=arguments.work,
            onefile=arguments.onefile,
            windowed=not arguments.console,
        )
    except BuildError as error:
        print(f"error: {error}")
        return 1

    if arguments.dry_run:
        print(shlex.join(command))
        return 0

    print("Starting build process...")
    print(f"Command: {shlex.join(command)}")
    try:
        subprocess.check_call(command)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Build failed: {error}")
        return 1

    print("Build completed successfully!")
    print("Executable output is in the dist directory (dist/ by default).")
    return 0


def build() -> int:
    """Backward-compatible entry point used by older instructions."""
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
