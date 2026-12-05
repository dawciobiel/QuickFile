# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Translation packages install into the user translation directory.

The installer validates the whole package before it touches the destination:
metadata, translations and every archive path. Reinstalling the same locale
replaces the previous version, so the update flow can reuse it.
"""

import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

from app.translation_installer import (
    InstalledTranslation,
    TranslationInstallationError,
    default_translations_dir,
    install,
    read_translation_versions,
)


def write_translation(
    directory,
    translation_id="pl_PL",
    version="1.0.0",
    translations=None,
    metadata=True,
):
    directory.mkdir(parents=True, exist_ok=True)
    if metadata is True:
        metadata = {
            "id": translation_id,
            "version": version,
            "name": translation_id,
        }
    if metadata:
        (directory / "metadata.json").write_text(json.dumps(metadata))
    if translations is not None:
        (directory / "translations.json").write_text(json.dumps(translations))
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


def test_a_translation_directory_is_installed(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    destination = tmp_path / "translations"

    result = install(source, dest=str(destination))

    assert result == InstalledTranslation(
        translation_id="pl_PL",
        version="1.0.0",
        path=str(destination / "pl_PL"),
    )
    assert (destination / "pl_PL" / "translations.json").is_file()


def test_a_translation_zip_is_installed(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    package = zip_directory(source, tmp_path / "pl_PL-1.0.0.zip")

    result = install(package, dest=str(tmp_path / "translations"))

    assert result.translation_id == "pl_PL"
    assert os.path.isfile(os.path.join(result.path, "metadata.json"))


def test_a_zip_with_one_wrapper_directory_is_installed(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    package = zip_directory(
        source, tmp_path / "pl_PL-1.0.0.zip", prefix=Path("pl_PL")
    )

    result = install(package, dest=str(tmp_path / "translations"))

    assert result.translation_id == "pl_PL"


def test_a_missing_package_is_refused(tmp_path):
    with pytest.raises(TranslationInstallationError, match="not found"):
        install(
            str(tmp_path / "missing.zip"),
            dest=str(tmp_path / "translations"),
        )


def test_metadata_is_required(tmp_path):
    source = write_translation(
        tmp_path / "source", metadata=False, translations={"Buttons.OK": "OK"}
    )

    with pytest.raises(TranslationInstallationError, match="metadata.json"):
        install(source, dest=str(tmp_path / "translations"))


def test_an_invalid_id_is_refused(tmp_path):
    source = write_translation(
        tmp_path / "source",
        translation_id="Polish",
        translations={"Buttons.OK": "OK"},
    )

    with pytest.raises(TranslationInstallationError, match="Invalid language id"):
        install(source, dest=str(tmp_path / "translations"))


def test_an_invalid_version_is_refused(tmp_path):
    source = write_translation(
        tmp_path / "source",
        version="1.0-beta",
        translations={"Buttons.OK": "OK"},
    )

    with pytest.raises(
        TranslationInstallationError, match="Invalid translation version"
    ):
        install(source, dest=str(tmp_path / "translations"))


def test_a_missing_translations_file_is_refused(tmp_path):
    source = write_translation(tmp_path / "source", translations=None)

    with pytest.raises(TranslationInstallationError, match="translations.json"):
        install(source, dest=str(tmp_path / "translations"))


def test_translations_must_be_an_object(tmp_path):
    source = write_translation(
        tmp_path / "source", translations=["not", "an", "object"]
    )

    with pytest.raises(TranslationInstallationError, match="must contain an object"):
        install(source, dest=str(tmp_path / "translations"))


@pytest.mark.parametrize(
    "translations",
    [
        {"Buttons.OK": ""},
        {"Buttons.OK": 1},
        {"": "OK"},
    ],
)
def test_every_translation_must_be_a_non_empty_string(tmp_path, translations):
    source = write_translation(tmp_path / "source", translations=translations)

    with pytest.raises(TranslationInstallationError, match="non-empty string"):
        install(source, dest=str(tmp_path / "translations"))


def test_two_metadata_files_are_refused(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    write_translation(
        source / "nested",
        translation_id="de_DE",
        translations={"Buttons.OK": "OK"},
    )
    package = zip_directory(source, tmp_path / "pl_PL-1.0.0.zip")

    with pytest.raises(
        TranslationInstallationError, match="exactly one metadata.json"
    ):
        install(package, dest=str(tmp_path / "translations"))


def test_a_path_outside_the_translation_is_refused(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    package = zip_directory(source, tmp_path / "pl_PL-1.0.0.zip")
    with zipfile.ZipFile(package, "a") as archive:
        archive.writestr("../evil.txt", "boom")

    with pytest.raises(TranslationInstallationError, match="outside the translation"):
        install(package, dest=str(tmp_path / "translations"))


def test_a_symlink_is_refused(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )
    package = zip_directory(source, tmp_path / "pl_PL-1.0.0.zip")
    with zipfile.ZipFile(package, "a") as archive:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "translations.json")

    with pytest.raises(TranslationInstallationError, match="symlink"):
        install(package, dest=str(tmp_path / "translations"))


def test_an_installed_translation_is_replaced(tmp_path):
    destination = tmp_path / "translations"
    first = write_translation(
        tmp_path / "v1",
        version="1.0.0",
        translations={"Buttons.OK": "OK"},
    )
    second = write_translation(
        tmp_path / "v2",
        version="2.0.0",
        translations={"Buttons.OK": "Gotowe"},
    )

    install(first, dest=str(destination))
    result = install(second, dest=str(destination))

    assert result.version == "2.0.0"
    content = json.loads(
        (destination / "pl_PL" / "translations.json").read_text()
    )
    assert content["Buttons.OK"] == "Gotowe"
    assert not list(destination.glob(".old-*"))
    assert not list(destination.glob(".install-*"))


def test_an_unexpected_identity_is_refused(tmp_path):
    source = write_translation(
        tmp_path / "source", translations={"Buttons.OK": "OK"}
    )

    with pytest.raises(TranslationInstallationError, match="expected"):
        install(
            source,
            dest=str(tmp_path / "translations"),
            expected=("de_DE", "1.0.0"),
        )


def test_installed_versions_come_from_metadata(tmp_path):
    install(
        write_translation(
            tmp_path / "source",
            translation_id="de_DE",
            version="1.2.0",
            translations={"Buttons.OK": "OK"},
        ),
        dest=tmp_path / "translations",
    )
    broken = tmp_path / "translations" / "broken"
    broken.mkdir()
    (broken / "metadata.json").write_text("{not json")

    assert read_translation_versions(tmp_path / "translations") == {
        "de_DE": "1.2.0"
    }


def test_the_default_directory_is_in_the_user_config():
    assert default_translations_dir().endswith(
        os.path.join(".config", "QuickFile", "translations")
    )
