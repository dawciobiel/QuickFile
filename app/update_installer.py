# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Install a verified QuickFile wheel, but only in a pip-managed copy.

A source checkout, a Nix environment and a PyInstaller bundle must never run
``pip install``: their files are managed elsewhere and a half-written update
would be worse than asking the user to install the verified wheel manually.

Specification: ``docs/architecture/update-check.md``.
"""

import importlib.metadata
import importlib.util
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.translation_manager import translation_manager

INSTALL_PIP = "pip"
INSTALL_NIX = "nix"
INSTALL_FROZEN = "frozen"
INSTALL_SOURCE = "source"
INSTALL_UNKNOWN = "unknown"

DISTRIBUTION_NAME = "QuickFile"
NIX_STORE_PREFIX = "/nix/store"


class UpdateInstallError(Exception):
    """Raised when the downloaded update cannot be installed."""


@dataclass(frozen=True)
class InstallResult:
    version: str
    output: str


def installation_kind(
    *,
    project_root: Optional[Path] = None,
    frozen: Optional[bool] = None,
    pip_available: Optional[bool] = None,
    prefix: Optional[str] = None,
    executable: Optional[str] = None,
    distribution_finder: Optional[Callable] = None,
) -> str:
    """Classify the running copy so only pip installations are updated."""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if prefix is None:
        prefix = sys.prefix
    if executable is None:
        executable = sys.executable
    if project_root is None:
        project_root = Path(__file__).resolve().parent.parent
    else:
        project_root = Path(project_root)
    if pip_available is None:
        pip_available = importlib.util.find_spec("pip") is not None
    if distribution_finder is None:
        distribution_finder = importlib.metadata.distribution

    if frozen:
        return INSTALL_FROZEN
    if _is_nix_path(prefix) or _is_nix_path(executable):
        return INSTALL_NIX
    if _is_source_checkout(project_root):
        return INSTALL_SOURCE
    if not pip_available:
        return INSTALL_UNKNOWN

    try:
        distribution_finder(DISTRIBUTION_NAME)
    except importlib.metadata.PackageNotFoundError:
        return INSTALL_UNKNOWN
    return INSTALL_PIP


def can_install(kind: str) -> bool:
    """Only a pip-managed QuickFile can install a wheel into itself."""
    return kind == INSTALL_PIP


def install_wheel(
    wheel_path: str,
    version: str,
    *,
    kind: str,
    runner: Optional[Callable] = None,
) -> InstallResult:
    """Run ``pip install`` on a wheel that was already verified."""
    if not can_install(kind):
        raise UpdateInstallError(
            translation_manager.translate(
                "UpdateInstaller",
                "Automatic installation is not available for this copy.",
            )
        )

    path = Path(wheel_path)
    if not path.is_file() or path.suffix.lower() != ".whl":
        raise UpdateInstallError(
            translation_manager.translate(
                "UpdateInstaller", "The update package is not a wheel."
            )
        )

    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--no-deps",
        "--no-index",
        str(path),
    ]
    if runner is None:
        runner = subprocess.run
    result = runner(command, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        if not detail:
            detail = translation_manager.translate(
                "UpdateInstaller",
                "pip install failed with exit code {code}.",
            ).format(code=result.returncode)
        raise UpdateInstallError(detail)

    return InstallResult(version=version, output=result.stdout or "")


def _is_nix_path(path: Optional[str]) -> bool:
    if not path:
        return False
    return str(path).startswith(NIX_STORE_PREFIX)


def _is_source_checkout(project_root: Path) -> bool:
    return (project_root / "pyproject.toml").is_file() and (
        project_root / "__version__.py"
    ).is_file()
