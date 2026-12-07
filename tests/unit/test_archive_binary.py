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
import zipfile
from pathlib import Path

import pytest

from app import release_assets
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


def make_windows_build(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / "QuickFile.exe").write_bytes(b"MZ")
    (root / "resources").mkdir()
    (root / "resources" / "icons").mkdir()
    (root / "resources" / "icons" / "cancel.svg").write_bytes(b"<svg/>")
    return root


def make_macos_build(root):
    app = root / "QuickFile.app"
    executable = app / "Contents" / "MacOS" / "QuickFile"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    resources = app / "Contents" / "Resources"
    resources.mkdir()
    (resources / "cancel.svg").write_bytes(b"<svg/>")
    return app


def test_the_archive_name_contains_version_and_platform():
    assert archive_binary.archive_name(
        "0.21.90", system="Linux", machine="x86_64"
    ) == "QuickFile-0.21.90-linux-x86_64.tar.gz"


def test_windows_uses_a_zip_archive():
    assert archive_binary.archive_name(
        "0.21.91", system="Windows", machine="AMD64"
    ) == "QuickFile-0.21.91-windows-x86_64.zip"


def test_macos_uses_a_tar_archive():
    assert archive_binary.archive_name(
        "0.21.91", system="Darwin", machine="arm64"
    ) == "QuickFile-0.21.91-macos-aarch64.tar.gz"


def test_common_machine_names_are_normalised():
    assert release_assets.normalize_machine("AMD64") == "x86_64"
    assert release_assets.normalize_machine("arm64") == "aarch64"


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


def test_windows_archive_has_a_top_level_directory(tmp_path):
    build = make_windows_build(tmp_path / "build")

    archive = archive_binary.create_archive(
        build,
        tmp_path / "release",
        version="0.21.91",
        system="Windows",
        machine="AMD64",
    )

    assert archive.name == "QuickFile-0.21.91-windows-x86_64.zip"
    with zipfile.ZipFile(archive) as bundle:
        names = sorted(bundle.namelist())
    assert "QuickFile/" in names
    assert "QuickFile/QuickFile.exe" in names
    assert "QuickFile/resources/icons/cancel.svg" in names


def test_windows_archive_is_deterministic(tmp_path):
    build = make_windows_build(tmp_path / "build")

    first = archive_binary.create_archive(
        build,
        tmp_path / "a",
        version="0.21.91",
        system="Windows",
        machine="AMD64",
    )
    second = archive_binary.create_archive(
        build,
        tmp_path / "b",
        version="0.21.91",
        system="Windows",
        machine="AMD64",
    )

    assert first.read_bytes() == second.read_bytes()


def test_macos_archive_keeps_the_app_bundle_and_executable_bit(tmp_path):
    app = make_macos_build(tmp_path / "dist")

    archive = archive_binary.create_archive(
        app,
        tmp_path / "release",
        version="0.21.91",
        system="Darwin",
        machine="arm64",
    )

    assert archive.name == "QuickFile-0.21.91-macos-aarch64.tar.gz"
    with tarfile.open(archive) as tar:
        names = sorted(tar.getnames())
        member = tar.getmember("QuickFile.app/Contents/MacOS/QuickFile")
    assert "QuickFile.app/Contents/Resources/cancel.svg" in names
    assert member.mode & 0o111


def test_macos_archive_keeps_symlinks(tmp_path):
    app = make_macos_build(tmp_path / "dist")
    target = app / "Contents" / "Frameworks" / "libdemo.1.dylib"
    target.parent.mkdir()
    target.write_bytes(b"binary")
    link = app / "Contents" / "Frameworks" / "libdemo.dylib"
    link.symlink_to("libdemo.1.dylib")

    archive = archive_binary.create_archive(
        app,
        tmp_path / "release",
        version="0.21.91",
        system="Darwin",
        machine="arm64",
    )

    with tarfile.open(archive) as tar:
        member = tar.getmember(
            "QuickFile.app/Contents/Frameworks/libdemo.dylib"
        )
    assert member.issym()
    assert member.linkname == "libdemo.1.dylib"


def test_macos_accepts_a_directory_containing_one_app(tmp_path):
    make_macos_build(tmp_path / "dist")

    archive = archive_binary.create_archive(
        tmp_path / "dist",
        tmp_path / "release",
        version="0.21.91",
        system="Darwin",
        machine="arm64",
    )

    with tarfile.open(archive) as tar:
        assert "QuickFile.app/Contents/MacOS/QuickFile" in tar.getnames()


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


def test_the_release_workflow_publishes_platform_archives():
    workflow_path = (
        Path(__file__).resolve().parents[2]
        / ".github"
        / "workflows"
        / "plugin-release.yml"
    )
    workflow = workflow_path.read_text(encoding="utf-8")

    assert "scripts/package_builder/build_app.py" in workflow
    assert "scripts/package_builder/archive_binary.py" in workflow
    assert "scripts/package_builder/smoke_binary.py" in workflow
    assert "--extra-asset dist/release/*.tar.gz" in workflow
    assert "--extra-asset dist/release/*.zip" in workflow
    assert "Verify the binary starts" in workflow
    assert "ubuntu-22.04" in workflow
    assert "windows-latest" in workflow
    assert "macos-latest" in workflow
    assert "actions/download-artifact@v4" in workflow
