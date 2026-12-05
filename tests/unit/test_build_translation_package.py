# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Translation packages are deterministic and accepted by the installer."""

import json
import zipfile

import pytest

from app.translation_installer import install
from scripts import build_translation_package as builder


def write_source(directory, languages=None):
    directory.mkdir(parents=True, exist_ok=True)
    languages = languages or {
        "pl_PL": {"version": "1.0.0", "name": "Polski"}
    }
    (directory / "metadata.json").write_text(json.dumps(languages))
    for locale_id, info in languages.items():
        (directory / f"{locale_id}.json").write_text(
            json.dumps(
                {
                    "Buttons.OK": f"OK {locale_id}",
                    "Buttons.Cancel": f"Cancel {locale_id}",
                }
            )
        )
    return directory


def test_a_package_is_named_after_the_id_and_version(tmp_path):
    source = write_source(tmp_path / "source")

    package = builder.build_package(
        "pl_PL", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    assert package.name == "pl_PL-1.0.0.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == [
            "metadata.json",
            "translations.json",
        ]
        metadata = json.loads(archive.read("metadata.json"))
        assert metadata["id"] == "pl_PL"
        assert metadata["version"] == "1.0.0"


def test_the_package_is_deterministic(tmp_path):
    source = write_source(tmp_path / "source")

    first = builder.build_package(
        "pl_PL", source_root=str(source), output_dir=str(tmp_path / "a")
    )
    second = builder.build_package(
        "pl_PL", source_root=str(source), output_dir=str(tmp_path / "b")
    )

    assert first.read_bytes() == second.read_bytes()


def test_the_package_installs(tmp_path):
    source = write_source(tmp_path / "source")
    package = builder.build_package(
        "pl_PL", source_root=str(source), output_dir=str(tmp_path / "dist")
    )

    result = install(package, dest=str(tmp_path / "translations"))

    assert result.translation_id == "pl_PL"
    assert result.version == "1.0.0"


def test_a_missing_language_file_is_refused(tmp_path):
    source = write_source(tmp_path / "source")
    (source / "pl_PL.json").unlink()

    with pytest.raises(builder.TranslationPackageError, match="pl_PL.json"):
        builder.build_package(
            "pl_PL",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_invalid_translation_content_is_refused(tmp_path):
    source = write_source(tmp_path / "source")
    (source / "pl_PL.json").write_text("[]")

    with pytest.raises(
        builder.TranslationPackageError, match="must contain an object"
    ):
        builder.build_package(
            "pl_PL",
            source_root=str(source),
            output_dir=str(tmp_path / "dist"),
        )


def test_main_builds_every_bundled_translation(tmp_path):
    exit_code = builder.main(["--all", "--output", str(tmp_path)])

    assert exit_code == 0
    assert sorted(path.name for path in tmp_path.glob("*.zip")) == [
        "en_US-1.0.0.zip",
        "pl_PL-1.0.0.zip",
    ]
