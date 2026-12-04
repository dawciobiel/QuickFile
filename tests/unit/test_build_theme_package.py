# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Theme packages are deterministic and accepted by the installer."""

import json
import zipfile

import pytest

from app.theme_installer import install
from scripts import build_theme_package as builder


def write_theme(directory, theme_id="nord", version="1.0.0"):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "metadata.json").write_text(
        json.dumps(
            {"id": theme_id, "version": version, "name": theme_id.title()}
        )
    )
    (directory / "palette.json").write_text(
        json.dumps({"foreground": "#fff", "background": "#000"})
    )
    (directory / "style.qss").write_text(
        "QWidget { color: @@foreground@@; background: @@background@@; }"
    )
    return directory


def test_a_package_is_named_after_the_id_and_version(tmp_path):
    source = write_theme(tmp_path / "source")

    package = builder.build_package(source, str(tmp_path / "dist"))

    assert package.name == "nord-1.0.0.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == [
            "metadata.json",
            "palette.json",
            "style.qss",
        ]


def test_the_package_is_deterministic(tmp_path):
    source = write_theme(tmp_path / "source")

    first = builder.build_package(source, str(tmp_path / "a"))
    second = builder.build_package(source, str(tmp_path / "b"))

    assert first.read_bytes() == second.read_bytes()


def test_the_package_installs(tmp_path):
    source = write_theme(tmp_path / "source")
    package = builder.build_package(source, str(tmp_path / "dist"))

    result = install(package, dest=str(tmp_path / "themes"))

    assert result.theme_id == "nord"
    assert result.version == "1.0.0"


def test_an_invalid_theme_is_refused(tmp_path):
    source = write_theme(tmp_path / "source")
    (source / "palette.json").unlink()

    with pytest.raises(builder.ThemePackageError, match="palette.json"):
        builder.build_package(source, str(tmp_path / "dist"))


def test_main_builds_every_bundled_theme(tmp_path):
    exit_code = builder.main(["--all", "--output", str(tmp_path)])

    assert exit_code == 0
    assert sorted(path.name for path in tmp_path.glob("*.zip")) == [
        "dark-1.0.0.zip",
        "light-1.0.0.zip",
        "monokai-1.0.0.zip",
    ]
