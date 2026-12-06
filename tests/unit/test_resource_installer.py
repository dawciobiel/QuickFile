# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resource packages install into the user resource directory safely.

The installer validates the family, the metadata, the payload suffix and every
archive path before replacing anything. A reinstall replaces the previous
family directory, which the update flow relies on.
"""

import json
import stat
import zipfile
from pathlib import Path

import pytest

from app.resource_installer import (
    InstalledResource,
    ResourceInstallationError,
    bundled_resource_versions,
    default_resources_dir,
    effective_resource_versions,
    install,
    installed_resource_ids,
    read_resource_versions,
    remove_installed_resources,
)


def write_resource(
    directory,
    resource_id="icons",
    version="1.0.0",
    files=None,
    metadata=True,
):
    directory.mkdir(parents=True, exist_ok=True)
    if metadata is True:
        metadata = {
            "id": resource_id,
            "version": version,
            "name": resource_id.title(),
        }
    if metadata:
        (directory / "metadata.json").write_text(json.dumps(metadata))
    files = files if files is not None else {"cancel.svg": b"<svg/>"}
    for name, content in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return directory


def zip_directory(source, archive_path, prefix=None, extra=None):
    with zipfile.ZipFile(archive_path, "w") as archive:
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(source)
            if prefix:
                name = prefix / name
            archive.write(path, name.as_posix())
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return archive_path


def test_a_resource_directory_is_installed(tmp_path):
    source = write_resource(
        tmp_path / "source",
        files={
            "cancel.svg": b"<svg/>",
            "fonts.google.com/copy.svg": b"<svg/>",
        },
    )
    destination = tmp_path / "resources"

    result = install(source, dest=str(destination))

    assert result == InstalledResource(
        resource_id="icons",
        version="1.0.0",
        path=str(destination / "icons"),
    )
    assert (destination / "icons" / "cancel.svg").is_file()
    assert (
        destination / "icons" / "fonts.google.com" / "copy.svg"
    ).is_file()
    assert (destination / "icons" / "metadata.json").is_file()


def test_a_resource_zip_is_installed(tmp_path):
    source = write_resource(tmp_path / "source")
    archive = zip_directory(source, tmp_path / "icons-1.0.0.zip")

    result = install(archive, dest=tmp_path / "resources")

    assert result.resource_id == "icons"
    assert (tmp_path / "resources" / "icons" / "cancel.svg").read_bytes() == (
        b"<svg/>"
    )


def test_a_zip_with_one_wrapper_directory_is_installed(tmp_path):
    source = write_resource(
        tmp_path / "source",
        files={"cancel.svg": b"<svg/>"},
        metadata={
            "id": "images",
            "version": "1.2.0",
        },
    )
    archive = zip_directory(
        source, tmp_path / "images-1.2.0.zip", prefix="package"
    )

    result = install(archive, dest=tmp_path / "resources")

    assert result.resource_id == "images"
    assert result.version == "1.2.0"


def test_a_missing_package_is_refused(tmp_path):
    with pytest.raises(ResourceInstallationError, match="not found"):
        install(tmp_path / "missing.zip", dest=tmp_path / "resources")


def test_metadata_is_required(tmp_path):
    source = write_resource(tmp_path / "source", metadata=False)

    with pytest.raises(ResourceInstallationError, match="metadata.json"):
        install(source, dest=tmp_path / "resources")


def test_an_unknown_resource_family_is_refused(tmp_path):
    source = write_resource(tmp_path / "source", resource_id="themes")

    with pytest.raises(ResourceInstallationError, match="resource family"):
        install(source, dest=tmp_path / "resources")


@pytest.mark.parametrize("family", ["ui", "config"])
def test_ui_and_config_cannot_be_installed(tmp_path, family):
    source = write_resource(tmp_path / "source", resource_id=family)

    with pytest.raises(ResourceInstallationError, match="resource family"):
        install(source, dest=tmp_path / "resources")


def test_an_invalid_id_is_refused(tmp_path):
    source = write_resource(tmp_path / "source", resource_id="Icons!")

    with pytest.raises(ResourceInstallationError, match="id"):
        install(source, dest=tmp_path / "resources")


def test_an_invalid_version_is_refused(tmp_path):
    source = write_resource(tmp_path / "source", version="1.0-beta")

    with pytest.raises(ResourceInstallationError, match="version"):
        install(source, dest=tmp_path / "resources")


def test_a_package_without_payload_is_refused(tmp_path):
    source = write_resource(tmp_path / "source", files={})

    with pytest.raises(ResourceInstallationError, match="resource files"):
        install(source, dest=tmp_path / "resources")


def test_a_sound_package_is_installed(tmp_path):
    source = write_resource(
        tmp_path / "source",
        resource_id="sounds",
        files={"success.wav": b"wav"},
    )

    result = install(source, dest=tmp_path / "resources")

    assert result.resource_id == "sounds"
    assert (tmp_path / "resources" / "sounds" / "success.wav").read_bytes() == (
        b"wav"
    )


def test_an_audio_file_in_an_image_family_is_refused(tmp_path):
    source = write_resource(
        tmp_path / "source",
        files={"success.wav": b"wav"},
    )

    with pytest.raises(ResourceInstallationError, match="unsupported file"):
        install(source, dest=tmp_path / "resources")


def test_an_image_file_in_the_sound_family_is_refused(tmp_path):
    source = write_resource(
        tmp_path / "source",
        resource_id="sounds",
        files={"cancel.svg": b"<svg/>"},
    )

    with pytest.raises(ResourceInstallationError, match="unsupported file"):
        install(source, dest=tmp_path / "resources")


def test_a_non_image_payload_is_refused(tmp_path):
    source = write_resource(
        tmp_path / "source", files={"cancel.svg": b"<svg/>", "run.py": b"x"}
    )

    with pytest.raises(ResourceInstallationError, match="unsupported file"):
        install(source, dest=tmp_path / "resources")


def test_two_metadata_files_are_refused(tmp_path):
    source = write_resource(tmp_path / "source")
    nested = source / "nested"
    nested.mkdir()
    (nested / "metadata.json").write_text("{}")

    with pytest.raises(ResourceInstallationError, match="exactly one"):
        install(source, dest=tmp_path / "resources")


def test_a_path_outside_the_package_is_refused(tmp_path):
    archive = zip_directory(
        write_resource(tmp_path / "source"),
        tmp_path / "icons-1.0.0.zip",
        extra={"../evil.svg": b"<svg/>"},
    )

    with pytest.raises(ResourceInstallationError, match="outside"):
        install(archive, dest=tmp_path / "resources")


def test_a_symlink_is_refused(tmp_path):
    archive = tmp_path / "icons-1.0.0.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr(
            "metadata.json", json.dumps({"id": "icons", "version": "1.0.0"})
        )
        info = zipfile.ZipInfo("cancel.svg")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        handle.writestr(info, "target.svg")

    with pytest.raises(ResourceInstallationError, match="symlink"):
        install(archive, dest=tmp_path / "resources")


def test_an_installed_family_is_replaced(tmp_path):
    destination = tmp_path / "resources"
    install(
        write_resource(
            tmp_path / "v1",
            version="1.0.0",
            files={"old.svg": b"<svg/>"},
        ),
        dest=destination,
    )
    install(
        write_resource(
            tmp_path / "v2",
            version="2.0.0",
            files={"new.svg": b"<svg/>"},
        ),
        dest=destination,
    )

    assert not (destination / "icons" / "old.svg").exists()
    assert (destination / "icons" / "new.svg").is_file()
    assert read_resource_versions(destination) == {"icons": "2.0.0"}


def test_an_unexpected_identity_is_refused(tmp_path):
    source = write_resource(tmp_path / "source", resource_id="icons")

    with pytest.raises(ResourceInstallationError, match="images"):
        install(
            source,
            dest=tmp_path / "resources",
            expected=("images", "1.0.0"),
        )


def test_installed_versions_come_from_metadata(tmp_path):
    destination = tmp_path / "resources"
    install(write_resource(tmp_path / "icons"), dest=destination)
    install(
        write_resource(
            tmp_path / "images", resource_id="images", version="1.1.0"
        ),
        dest=destination,
    )
    broken = destination / "broken"
    broken.mkdir()
    (broken / "metadata.json").write_text("{not json")

    assert read_resource_versions(destination) == {
        "icons": "1.0.0",
        "images": "1.1.0",
    }


def test_bundled_versions_come_from_the_resource_metadata(tmp_path):
    metadata = tmp_path / "resource-packages.json"
    metadata.write_text(
        json.dumps(
            {
                "icons": {"version": "1.0.0"},
                "images": {"version": "2.0.0"},
                "sounds": {"version": "3.0.0"},
                "themes": {"version": "9.0.0"},
            }
        )
    )

    assert bundled_resource_versions(metadata) == {
        "icons": "1.0.0",
        "images": "2.0.0",
        "sounds": "3.0.0",
    }


def test_effective_versions_let_installed_packages_win(tmp_path):
    metadata = tmp_path / "resource-packages.json"
    metadata.write_text(
        json.dumps(
            {
                "icons": {"version": "1.0.0"},
                "images": {"version": "1.0.0"},
            }
        )
    )
    destination = tmp_path / "resources"
    install(
        write_resource(
            tmp_path / "icons", resource_id="icons", version="1.1.0"
        ),
        dest=destination,
    )

    assert effective_resource_versions(
        metadata_path=metadata, user_dir=destination
    ) == {"icons": "1.1.0", "images": "1.0.0"}


def test_installed_resources_can_be_removed(tmp_path):
    destination = tmp_path / "resources"
    install(write_resource(tmp_path / "icons"), dest=destination)
    install(
        write_resource(
            tmp_path / "sounds",
            resource_id="sounds",
            files={"success.wav": b"wav"},
        ),
        dest=destination,
    )
    unrelated = destination / "themes" / "dark"
    unrelated.mkdir(parents=True)
    (unrelated / "style.qss").write_text("body {}")

    removed = remove_installed_resources(destination)

    assert removed == ["icons", "sounds"]
    assert not (destination / "icons").exists()
    assert not (destination / "sounds").exists()
    assert (unrelated / "style.qss").is_file()
    assert read_resource_versions(destination) == {}


def test_removing_resources_without_a_directory_is_a_no_op(tmp_path):
    assert remove_installed_resources(tmp_path / "missing") == []


def test_installed_ids_include_a_broken_package(tmp_path):
    destination = tmp_path / "resources"
    broken = destination / "sounds"
    broken.mkdir(parents=True)
    (broken / "metadata.json").write_text("{not json")
    (destination / "themes").mkdir()

    assert installed_resource_ids(destination) == ["sounds"]
    assert read_resource_versions(destination) == {}


def test_the_default_directory_is_in_the_user_config(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert default_resources_dir() == str(
        Path(tmp_path) / ".config" / "QuickFile" / "resources"
    )
