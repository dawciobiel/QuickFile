# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Release archives wrap a PyInstaller build for GitHub Releases.

The archive is deterministic and keeps the executable bit, so a downloaded
beta can be unpacked and started directly.

Specification: ``BUILDING.md``.
"""

import gzip
import os
import tarfile
from pathlib import Path

import pytest

from scripts.package_builder import archive_binary


def make_build(root, name="QuickFile"):
    root.mkdir(parents=True, exist_ok=True)
    executable = root / name
    executable.write_bytes(b"#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    (root / "resources").mkdir()
    (root / "resources" / "icons").mkdir()
    (root / "resources" / "icons" / "cancel.svg").write_bytes(b"<svg/>")
    return root


def test_the_archive_name_contains_version_and_platform():
    assert archive_binary.archive_name(
        "0.21.90", system="Linux", machine="x86_64"
    ) == "QuickFile-0.21.90-linux-x86_64.tar.gz"


def test_common_machine_names_are_normalised():
    assert archive_binary.normalize_machine("AMD64") == "x86_64"
    assert archive_binary.normalize_machine("arm64") == "aarch64"


def test_the_archive_has_a_top_level_directory(tmp_path):
    build = make_build(tmp_path / "build")

    archive = archive_binary.create_archive(
        build,
        tmp_path / "release",
        version="0.21.90",
        system="Linux",
        machine="x86_64",
    )

    with tarfile.open(archive) as tar:
        names = sorted(tar.getnames())
    assert "QuickFile/QuickFile" in names
    assert "QuickFile/resources/icons/cancel.svg" in names


def test_the_executable_bit_is_kept(tmp_path):
    build = make_build(tmp_path / "build")

    archive = archive_binary.create_archive(
        build,
        tmp_path / "release",
        version="0.21.90",
        system="Linux",
        machine="x86_64",
    )

    with tarfile.open(archive) as tar:
        member = tar.getmember("QuickFile/QuickFile")
    assert member.mode & 0o111


def test_the_archive_is_deterministic(tmp_path):
    build = make_build(tmp_path / "build")

    first = archive_binary.create_archive(
        build,
        tmp_path / "a",
        version="0.21.90",
        system="Linux",
        machine="x86_64",
    )
    second = archive_binary.create_archive(
        build,
        tmp_path / "b",
        version="0.21.90",
        system="Linux",
        machine="x86_64",
    )

    assert first.read_bytes() == second.read_bytes()
    with gzip.open(first) as handle:
        assert handle.read()


def test_a_missing_build_is_refused(tmp_path):
    with pytest.raises(archive_binary.ArchiveError, match="not found"):
        archive_binary.create_archive(
            tmp_path / "missing",
            tmp_path / "release",
            version="0.21.90",
        )


def test_a_build_without_the_executable_is_refused(tmp_path):
    build = tmp_path / "build"
    build.mkdir()

    with pytest.raises(archive_binary.ArchiveError, match="executable"):
        archive_binary.create_archive(
            build,
            tmp_path / "release",
            version="0.21.90",
        )


def test_main_prints_the_archive_path(tmp_path, capsys):
    build = make_build(tmp_path / "build")

    exit_code = archive_binary.main(
        [
            "--source",
            str(build),
            "--output",
            str(tmp_path / "release"),
            "--version",
            "0.21.90",
            "--system",
            "Linux",
            "--machine",
            "x86_64",
        ]
    )

    assert exit_code == 0
    output = capsys.readouterr().out.strip()
    assert os.path.basename(output) == "QuickFile-0.21.90-linux-x86_64.tar.gz"


def test_the_release_workflow_publishes_the_linux_archive():
    workflow_path = (
        Path(__file__).resolve().parents[2]
        / ".github"
        / "workflows"
        / "plugin-release.yml"
    )
    workflow = workflow_path.read_text(encoding="utf-8")

    assert "scripts/package_builder/build_app.py" in workflow
    assert "scripts/package_builder/archive_binary.py" in workflow
    assert "--extra-asset dist/release/*.tar.gz" in workflow
    assert "Verify the Linux binary starts" in workflow
    assert "runs-on: ubuntu-22.04" in workflow
