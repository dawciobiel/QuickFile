# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Automatic installation is limited to pip-managed QuickFile copies.

A source checkout, a Nix environment and a PyInstaller bundle must never run
``pip install``: their files are managed elsewhere and a half-written update
would be worse than asking the user to install the verified wheel manually.
"""

import subprocess
import types

import pytest

from app import update_installer
from app.update_installer import (
    INSTALL_FROZEN,
    INSTALL_NIX,
    INSTALL_PIP,
    INSTALL_SOURCE,
    INSTALL_UNKNOWN,
    UpdateInstallError,
    can_install,
    install_wheel,
    installation_kind,
)


def distribution_found(_name):
    return types.SimpleNamespace(version="0.21.76")


def distribution_missing(_name):
    raise update_installer.importlib.metadata.PackageNotFoundError


def test_a_frozen_bundle_is_not_installable(tmp_path):
    assert (
        installation_kind(
            project_root=tmp_path, frozen=True, pip_available=True
        )
        == INSTALL_FROZEN
    )


def test_a_nix_environment_is_not_installable(tmp_path):
    assert (
        installation_kind(
            project_root=tmp_path,
            prefix="/nix/store/abc-python",
            executable="/nix/store/abc-python/bin/python",
            frozen=False,
            pip_available=True,
        )
        == INSTALL_NIX
    )


def test_a_source_checkout_is_not_installable(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    (tmp_path / "__version__.py").write_text('__version__ = "0.21.76"\n')

    assert (
        installation_kind(
            project_root=tmp_path,
            prefix="/usr",
            executable="/usr/bin/python",
            frozen=False,
            pip_available=True,
            distribution_finder=distribution_found,
        )
        == INSTALL_SOURCE
    )


def test_a_pip_installation_is_installable(tmp_path):
    assert (
        installation_kind(
            project_root=tmp_path,
            prefix="/home/user/.venv",
            executable="/home/user/.venv/bin/python",
            frozen=False,
            pip_available=True,
            distribution_finder=distribution_found,
        )
        == INSTALL_PIP
    )


def test_an_unknown_distribution_is_not_installable(tmp_path):
    assert (
        installation_kind(
            project_root=tmp_path,
            prefix="/usr",
            executable="/usr/bin/python",
            frozen=False,
            pip_available=True,
            distribution_finder=distribution_missing,
        )
        == INSTALL_UNKNOWN
    )


def test_a_missing_pip_is_not_installable(tmp_path):
    assert (
        installation_kind(
            project_root=tmp_path,
            prefix="/usr",
            executable="/usr/bin/python",
            frozen=False,
            pip_available=False,
            distribution_finder=distribution_found,
        )
        == INSTALL_UNKNOWN
    )


def test_only_pip_is_installable():
    assert can_install(INSTALL_PIP)
    for kind in (
        INSTALL_FROZEN,
        INSTALL_NIX,
        INSTALL_SOURCE,
        INSTALL_UNKNOWN,
    ):
        assert not can_install(kind)


def test_a_non_wheel_file_is_refused(tmp_path):
    package = tmp_path / "package.zip"
    package.write_bytes(b"not a wheel")

    with pytest.raises(UpdateInstallError, match="not a wheel"):
        install_wheel(str(package), "0.21.77", kind=INSTALL_PIP)


def test_a_missing_wheel_is_refused(tmp_path):
    with pytest.raises(UpdateInstallError, match="not a wheel"):
        install_wheel(
            str(tmp_path / "missing.whl"), "0.21.77", kind=INSTALL_PIP
        )


def test_pip_is_called_with_the_verified_wheel(tmp_path):
    wheel = tmp_path / "QuickFile-0.21.77-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    calls = []

    def runner(command, capture_output, text):
        calls.append((command, capture_output, text))
        return subprocess.CompletedProcess(command, 0, "installed", "")

    result = install_wheel(
        str(wheel), "0.21.77", runner=runner, kind=INSTALL_PIP
    )

    assert calls == [
        (
            [
                update_installer.sys.executable,
                "-m",
                "pip",
                "install",
                "--upgrade",
                "--no-deps",
                "--no-index",
                str(wheel),
            ],
            True,
            True,
        )
    ]
    assert result.version == "0.21.77"
    assert "installed" in result.output


def test_a_failed_pip_run_is_reported(tmp_path):
    wheel = tmp_path / "QuickFile-0.21.77-py3-none-any.whl"
    wheel.write_bytes(b"wheel")

    def runner(command, capture_output, text):
        return subprocess.CompletedProcess(command, 2, "", "permission denied")

    with pytest.raises(UpdateInstallError, match="permission denied"):
        install_wheel(str(wheel), "0.21.77", runner=runner, kind=INSTALL_PIP)


def test_install_is_refused_outside_pip(tmp_path):
    wheel = tmp_path / "QuickFile-0.21.77-py3-none-any.whl"
    wheel.write_bytes(b"wheel")

    with pytest.raises(UpdateInstallError, match="not available"):
        install_wheel(str(wheel), "0.21.77", kind=INSTALL_NIX)
