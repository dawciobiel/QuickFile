# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resource packages are deterministic and accepted by the installer."""

import json
import zipfile

import pytest

from app.resource_installer import install
from scripts import build_resource_package as builder


def write_source(directory, families=None, files=None):
    directory.mkdir(parents=True, exist_ok=True)
    families = families or {
        "icons": {"name": "Icons", "version": "1.0.0"}
    }
    (directory / "resource-packages.json").write_text(json.dumps(families))
    for family in families:
        family_dir = directory / family
        family_dir.mkdir(parents=True, exist_ok=True)
        payload = "success.wav" if family == "sounds" else "cancel.svg"
        (family_dir / payload).write_bytes(b"<svg/>")
    for name, content in (files or {}).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return directory


def test_a_package_is_named_after_the_id_and_version(tmp_path):
    source = write_source(tmp_path / "source")

    package = builder.build_package(
        "icons", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    assert package.name == "icons-1.0.0.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == [
            "cancel.svg",
            "metadata.json",
        ]
        metadata = json.loads(archive.read("metadata.json"))
        assert metadata["id"] == "icons"
        assert metadata["version"] == "1.0.0"


def test_nested_files_are_packaged(tmp_path):
    source = write_source(tmp_path / "source")
    nested = source / "icons" / "fonts.google.com"
    nested.mkdir(parents=True)
    (nested / "copy.svg").write_bytes(b"<svg/>")

    package = builder.build_package(
        "icons", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    with zipfile.ZipFile(package) as archive:
        assert "fonts.google.com/copy.svg" in archive.namelist()


def test_the_package_is_deterministic(tmp_path):
    source = write_source(tmp_path / "source")

    first = builder.build_package(
        "icons", source_root=str(source), output_dir=str(tmp_path / "a")
    )
    second = builder.build_package(
        "icons", source_root=str(source), output_dir=str(tmp_path / "b")
    )

    assert first.read_bytes() == second.read_bytes()


def test_the_package_installs(tmp_path):
    source = write_source(tmp_path / "source")
    package = builder.build_package(
        "icons", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    result = install(package, dest=str(tmp_path / "resources"))

    assert result.resource_id == "icons"
    assert result.version == "1.0.0"


def test_a_missing_family_directory_is_refused(tmp_path):
    source = write_source(tmp_path / "source")
    (source / "icons" / "cancel.svg").unlink()
    (source / "icons").rmdir()

    with pytest.raises(builder.ResourcePackageError, match="icons"):
        builder.build_package(
            "icons",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_an_empty_family_directory_is_refused(tmp_path):
    source = write_source(tmp_path / "source")
    (source / "icons" / "cancel.svg").unlink()

    with pytest.raises(builder.ResourcePackageError, match="no files"):
        builder.build_package(
            "icons",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_a_missing_version_metadata_is_refused(tmp_path):
    source = write_source(tmp_path / "source")
    (source / "resource-packages.json").unlink()

    with pytest.raises(builder.ResourcePackageError, match="resource-packages"):
        builder.build_package(
            "icons",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_an_unknown_family_is_refused(tmp_path):
    source = write_source(tmp_path / "source")

    with pytest.raises(builder.ResourcePackageError, match="themes"):
        builder.build_package(
            "themes",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_a_sound_package_is_built(tmp_path):
    source = write_source(
        tmp_path / "source",
        families={"sounds": {"name": "Sounds", "version": "1.1.0"}},
    )

    package = builder.build_package(
        "sounds", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    assert package.name == "sounds-1.1.0.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == [
            "metadata.json",
            "success.wav",
        ]


def test_main_builds_every_bundled_family(tmp_path):
    exit_code = builder.main(["--all", "--output", str(tmp_path)])

    assert exit_code == 0
    assert sorted(path.name for path in tmp_path.glob("*.zip")) == [
        "icons-1.0.0.zip",
        "images-1.0.0.zip",
        "sounds-1.0.0.zip",
    ]
