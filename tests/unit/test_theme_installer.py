# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Theme packages install into the user theme directory.

The installer validates the whole package before it touches the destination:
metadata, palette, stylesheet and every archive path. Reinstalling the same
theme replaces the previous version, so a later update stage can reuse it.
"""

import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

from app.theme_installer import (
    InstalledTheme,
    ThemeInstallationError,
    default_themes_dir,
    install,
)


def write_theme(
    directory,
    theme_id="nord",
    version="1.0.0",
    palette=None,
    style="QWidget { color: @@foreground@@; }",
    file_styles=None,
    metadata=True,
):
    directory.mkdir(parents=True, exist_ok=True)
    if metadata is True:
        metadata = {"id": theme_id, "version": version, "name": theme_id.title()}
    if metadata:
        (directory / "metadata.json").write_text(json.dumps(metadata))
    if palette is not None:
        (directory / "palette.json").write_text(json.dumps(palette))
    if style is not None:
        (directory / "style.qss").write_text(style)
    if file_styles is not None:
        (directory / "file_styles.json").write_text(json.dumps(file_styles))
    return directory


def zip_directory(source, archive_path, prefix=None):
    with zipfile.ZipFile(archive_path, "w") as archive:
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(source)
            if prefix:
                name = prefix / name
            archive.write(path, name.as_posix())
    return archive_path


def test_a_theme_directory_is_installed(tmp_path):
    source = write_theme(
        tmp_path / "source",
        palette={"foreground": "#fff"},
        file_styles={"file_styles": {}},
    )
    destination = tmp_path / "themes"

    result = install(source, dest=str(destination))

    assert result == InstalledTheme(
        theme_id="nord",
        version="1.0.0",
        path=str(destination / "nord"),
    )
    assert (destination / "nord" / "palette.json").is_file()
    assert (destination / "nord" / "style.qss").is_file()


def test_a_theme_zip_is_installed(tmp_path):
    source = write_theme(tmp_path / "source", palette={"foreground": "#fff"})
    package = zip_directory(source, tmp_path / "nord-1.0.0.zip")

    result = install(package, dest=str(tmp_path / "themes"))

    assert result.theme_id == "nord"
    assert os.path.isfile(os.path.join(result.path, "metadata.json"))


def test_a_zip_with_one_wrapper_directory_is_installed(tmp_path):
    source = write_theme(tmp_path / "source", palette={"foreground": "#fff"})
    package = zip_directory(
        source, tmp_path / "nord-1.0.0.zip", prefix=Path("nord")
    )

    result = install(package, dest=str(tmp_path / "themes"))

    assert result.theme_id == "nord"


def test_a_missing_package_is_refused(tmp_path):
    with pytest.raises(ThemeInstallationError, match="not found"):
        install(str(tmp_path / "missing.zip"), dest=str(tmp_path / "themes"))


def test_metadata_is_required(tmp_path):
    source = write_theme(
        tmp_path / "source", metadata=False, palette={"foreground": "#fff"}
    )

    with pytest.raises(ThemeInstallationError, match="metadata.json"):
        install(source, dest=str(tmp_path / "themes"))


def test_an_invalid_id_is_refused(tmp_path):
    source = write_theme(
        tmp_path / "source",
        theme_id="Nord",
        palette={"foreground": "#fff"},
    )

    with pytest.raises(ThemeInstallationError, match="Invalid theme id"):
        install(source, dest=str(tmp_path / "themes"))


def test_an_invalid_version_is_refused(tmp_path):
    source = write_theme(
        tmp_path / "source",
        version="1.0-beta",
        palette={"foreground": "#fff"},
    )

    with pytest.raises(ThemeInstallationError, match="Invalid theme version"):
        install(source, dest=str(tmp_path / "themes"))


def test_a_missing_palette_is_refused(tmp_path):
    source = write_theme(tmp_path / "source", palette=None)

    with pytest.raises(ThemeInstallationError, match="palette.json"):
        install(source, dest=str(tmp_path / "themes"))


def test_a_missing_stylesheet_is_refused(tmp_path):
    source = write_theme(
        tmp_path / "source", palette={"foreground": "#fff"}, style=None
    )

    with pytest.raises(ThemeInstallationError, match="style.qss"):
        install(source, dest=str(tmp_path / "themes"))


def test_a_missing_palette_placeholder_is_refused(tmp_path):
    source = write_theme(
        tmp_path / "source",
        palette={"background": "#000"},
        style="QWidget { color: @@foreground@@; }",
    )

    with pytest.raises(ThemeInstallationError, match="foreground"):
        install(source, dest=str(tmp_path / "themes"))


def test_two_metadata_files_are_refused(tmp_path):
    source = write_theme(tmp_path / "source", palette={"foreground": "#fff"})
    write_theme(
        source / "nested",
        theme_id="other",
        palette={"foreground": "#fff"},
    )
    package = zip_directory(source, tmp_path / "nord-1.0.0.zip")

    with pytest.raises(ThemeInstallationError, match="exactly one metadata.json"):
        install(package, dest=str(tmp_path / "themes"))


def test_a_path_outside_the_theme_is_refused(tmp_path):
    source = write_theme(tmp_path / "source", palette={"foreground": "#fff"})
    package = zip_directory(source, tmp_path / "nord-1.0.0.zip")
    with zipfile.ZipFile(package, "a") as archive:
        archive.writestr("../evil.txt", "boom")

    with pytest.raises(ThemeInstallationError, match="outside the theme"):
        install(package, dest=str(tmp_path / "themes"))


def test_a_symlink_is_refused(tmp_path):
    source = write_theme(tmp_path / "source", palette={"foreground": "#fff"})
    package = zip_directory(source, tmp_path / "nord-1.0.0.zip")
    with zipfile.ZipFile(package, "a") as archive:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "palette.json")

    with pytest.raises(ThemeInstallationError, match="symlink"):
        install(package, dest=str(tmp_path / "themes"))


def test_an_installed_theme_is_replaced(tmp_path):
    destination = tmp_path / "themes"
    first = write_theme(
        tmp_path / "v1", version="1.0.0", palette={"foreground": "#111"}
    )
    second = write_theme(
        tmp_path / "v2", version="2.0.0", palette={"foreground": "#222"}
    )

    install(first, dest=str(destination))
    result = install(second, dest=str(destination))

    assert result.version == "2.0.0"
    palette = json.loads((destination / "nord" / "palette.json").read_text())
    assert palette["foreground"] == "#222"
    assert not list(destination.glob(".old-*"))
    assert not list(destination.glob(".install-*"))


def test_the_default_directory_is_in_the_user_config():
    assert default_themes_dir().endswith(
        os.path.join(".config", "QuickFile", "themes")
    )
