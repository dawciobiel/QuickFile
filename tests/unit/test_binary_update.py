# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""A downloaded binary update is unpacked next to the running installation.

Staging never touches the running installation. It validates every archive
member, extracts the payload into a hidden directory and copies the current
installation there as a backup. Applying the staged files is a later stage.

Specification: ``docs/architecture/update-check.md``.
"""

import io
import os
import stat
import tarfile
import zipfile

import pytest

from app.binary_update import (
    BinaryUpdateError,
    binary_install_root,
    stage_binary_update,
)

LINUX_ARCHIVE = "QuickFile-0.21.93-linux-x86_64.tar.gz"
WINDOWS_ARCHIVE = "QuickFile-0.21.93-windows-x86_64.zip"
MACOS_ARCHIVE = "QuickFile-0.21.93-macos-aarch64.tar.gz"


def make_install(tmp_path, system="Linux"):
    if system == "Darwin":
        root = tmp_path / "QuickFile.app"
        executable = root / "Contents" / "MacOS" / "QuickFile"
        resources = root / "Contents" / "Resources"
    elif system == "Windows":
        root = tmp_path / "QuickFile"
        executable = root / "QuickFile.exe"
        resources = root / "resources"
    else:
        root = tmp_path / "QuickFile"
        executable = root / "QuickFile"
        resources = root / "resources"

    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(b"old executable")
    executable.chmod(0o755)
    resources.mkdir(parents=True, exist_ok=True)
    (resources / "old.txt").write_text("old", encoding="utf-8")
    return root, executable


def add_tar_file(archive, name, data=b"", mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    archive.addfile(info, io.BytesIO(data))


def add_tar_dir(archive, name, mode=0o755):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = mode
    archive.addfile(info)


def add_tar_symlink(archive, name, target):
    info = tarfile.TarInfo(name)
    info.type = tarfile.SYMTYPE
    info.linkname = target
    info.mode = 0o777
    archive.addfile(info)


def add_tar_hardlink(archive, name, target):
    info = tarfile.TarInfo(name)
    info.type = tarfile.LNKTYPE
    info.linkname = target
    info.mode = 0o644
    archive.addfile(info)


def make_tar(tmp_path, populate, name=LINUX_ARCHIVE):
    path = tmp_path / name
    with tarfile.open(path, "w:gz") as archive:
        populate(archive)
    return path


def add_zip_file(archive, name, data=b"", mode=0o644):
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = ((stat.S_IFREG | mode) & 0xFFFF) << 16
    archive.writestr(info, data)


def add_zip_dir(archive, name):
    info = zipfile.ZipInfo(name.rstrip("/") + "/")
    info.create_system = 3
    info.external_attr = (((stat.S_IFDIR | 0o755) & 0xFFFF) << 16) | 0x10
    archive.writestr(info, b"")


def add_zip_symlink(archive, name, target):
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = ((stat.S_IFLNK | 0o777) & 0xFFFF) << 16
    archive.writestr(info, target.encode("utf-8"))


def make_zip(tmp_path, populate, name=WINDOWS_ARCHIVE):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        populate(archive)
    return path


def linux_payload(archive):
    add_tar_dir(archive, "QuickFile")
    add_tar_file(archive, "QuickFile/QuickFile", b"new", 0o755)
    add_tar_file(archive, "QuickFile/_internal/new.txt", b"new")


def windows_payload(archive):
    add_zip_dir(archive, "QuickFile")
    add_zip_file(archive, "QuickFile/QuickFile.exe", b"new", 0o755)
    add_zip_file(archive, "QuickFile/_internal/new.txt", b"new")


def macos_payload(archive):
    add_tar_dir(archive, "QuickFile.app")
    add_tar_dir(archive, "QuickFile.app/Contents")
    add_tar_dir(archive, "QuickFile.app/Contents/MacOS")
    add_tar_file(
        archive,
        "QuickFile.app/Contents/MacOS/QuickFile",
        b"new",
        0o755,
    )
    add_tar_dir(archive, "QuickFile.app/Contents/Resources")
    add_tar_dir(archive, "QuickFile.app/Contents/Resources/plugins")
    add_tar_file(
        archive,
        "QuickFile.app/Contents/Resources/plugins/keep.txt",
        b"keep",
    )
    add_tar_dir(archive, "QuickFile.app/Contents/Frameworks")
    add_tar_symlink(
        archive,
        "QuickFile.app/Contents/Frameworks/plugins",
        "../Resources/plugins",
    )


def test_the_install_root_for_linux_is_the_executable_directory(tmp_path):
    root, executable = make_install(tmp_path)

    assert (
        binary_install_root(executable=executable, frozen=True) == root
    )


def test_the_install_root_for_windows_is_the_executable_directory(tmp_path):
    root, executable = make_install(tmp_path, "Windows")

    assert (
        binary_install_root(executable=executable, frozen=True) == root
    )


def test_the_install_root_for_macos_is_the_app_bundle(tmp_path):
    root, executable = make_install(tmp_path, "Darwin")

    assert (
        binary_install_root(executable=executable, frozen=True) == root
    )


def test_a_non_frozen_copy_cannot_be_updated():
    with pytest.raises(BinaryUpdateError, match="standalone"):
        binary_install_root(frozen=False)


def test_a_linux_update_is_staged_with_a_backup(tmp_path):
    root, _executable = make_install(tmp_path)
    archive = make_tar(tmp_path, linux_payload)

    staged = stage_binary_update(
        archive, "0.21.93", install_root=root, system="Linux"
    )

    assert staged.install_root == root
    assert staged.staging_root.parent == root.parent
    assert staged.payload_root == staged.staging_root / "payload" / "QuickFile"
    assert (staged.payload_root / "QuickFile").read_bytes() == b"new"
    assert os.access(staged.payload_root / "QuickFile", os.X_OK)
    assert (
        staged.payload_root / "_internal" / "new.txt"
    ).read_text(encoding="utf-8") == "new"
    assert (
        staged.backup_root / "QuickFile"
    ).read_bytes() == b"old executable"
    assert (root / "QuickFile").read_bytes() == b"old executable"
    assert (root / "resources" / "old.txt").read_text(encoding="utf-8") == "old"


def test_a_windows_update_is_staged_from_a_zip(tmp_path):
    root, _executable = make_install(tmp_path, "Windows")
    archive = make_zip(tmp_path, windows_payload)

    staged = stage_binary_update(
        archive, "0.21.93", install_root=root, system="Windows"
    )

    assert staged.payload_root == staged.staging_root / "payload" / "QuickFile"
    assert (staged.payload_root / "QuickFile.exe").read_bytes() == b"new"
    assert (
        staged.backup_root / "QuickFile.exe"
    ).read_bytes() == b"old executable"


def test_a_macos_update_keeps_relative_symlinks_inside_the_bundle(tmp_path):
    root, _executable = make_install(tmp_path, "Darwin")
    frameworks = root / "Contents" / "Frameworks"
    frameworks.mkdir()
    os.symlink("../Resources", frameworks / "resources")
    archive = make_tar(tmp_path, macos_payload, MACOS_ARCHIVE)

    staged = stage_binary_update(
        archive, "0.21.93", install_root=root, system="Darwin"
    )

    assert staged.payload_root.name == "QuickFile.app"
    link = staged.payload_root / "Contents" / "Frameworks" / "plugins"
    assert link.is_symlink()
    assert (link / "keep.txt").read_text(encoding="utf-8") == "keep"
    backup_link = staged.backup_root / "Contents" / "Resources" / "old.txt"
    assert backup_link.read_text(encoding="utf-8") == "old"
    assert (
        staged.backup_root / "Contents" / "Frameworks" / "resources"
    ).is_symlink()


@pytest.mark.parametrize(
    "bad_name",
    [
        "../evil.txt",
        "QuickFile/../../evil.txt",
        "/absolute/evil.txt",
        "C:/evil.txt",
        "QuickFile\\evil.txt",
    ],
)
def test_an_unsafe_archive_path_is_rejected(tmp_path, bad_name):
    root, _executable = make_install(tmp_path)
    archive = make_tar(
        tmp_path,
        lambda handle: add_tar_file(handle, bad_name, b"evil"),
    )

    with pytest.raises(BinaryUpdateError, match="path|outside|invalid"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )

    assert not list(tmp_path.glob(".quickfile-update-*"))


def test_a_symlink_escaping_the_staging_directory_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path, "Darwin")

    def populate(archive):
        macos_payload(archive)
        add_tar_symlink(
            archive,
            "QuickFile.app/Contents/escape",
            "../../../outside",
        )

    archive = make_tar(tmp_path, populate, MACOS_ARCHIVE)

    with pytest.raises(BinaryUpdateError, match="symlink|outside"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Darwin"
        )


def test_an_absolute_symlink_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path, "Darwin")

    def populate(archive):
        macos_payload(archive)
        add_tar_symlink(
            archive,
            "QuickFile.app/Contents/escape",
            "/etc/passwd",
        )

    archive = make_tar(tmp_path, populate, MACOS_ARCHIVE)

    with pytest.raises(BinaryUpdateError, match="symlink|outside|invalid"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Darwin"
        )


def test_a_zip_symlink_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path, "Windows")

    def populate(archive):
        add_zip_dir(archive, "QuickFile")
        add_zip_file(archive, "QuickFile/QuickFile.exe", b"new", 0o755)
        add_zip_symlink(archive, "QuickFile/link", "QuickFile.exe")

    archive = make_zip(tmp_path, populate)

    with pytest.raises(BinaryUpdateError, match="symlink"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Windows"
        )


def test_a_missing_executable_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path)
    archive = make_tar(
        tmp_path,
        lambda handle: add_tar_file(handle, "QuickFile/README", b"no"),
    )

    with pytest.raises(BinaryUpdateError, match="executable"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_more_than_one_top_level_entry_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path)

    def populate(archive):
        linux_payload(archive)
        add_tar_file(archive, "Other/file.txt", b"other")

    archive = make_tar(tmp_path, populate)

    with pytest.raises(BinaryUpdateError, match="top-level"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_the_extracted_size_limit_is_enforced(tmp_path, monkeypatch):
    root, _executable = make_install(tmp_path)
    archive = make_tar(tmp_path, linux_payload)
    monkeypatch.setattr("app.binary_update.MAX_EXTRACTED_BYTES", 4)

    with pytest.raises(BinaryUpdateError, match="too large"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_the_entry_limit_is_enforced(tmp_path, monkeypatch):
    root, _executable = make_install(tmp_path)
    archive = make_tar(tmp_path, linux_payload)
    monkeypatch.setattr("app.binary_update.MAX_ARCHIVE_ENTRIES", 1)

    with pytest.raises(BinaryUpdateError, match="too many"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_an_unreadable_archive_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path)
    archive = tmp_path / LINUX_ARCHIVE
    archive.write_bytes(b"not an archive")

    with pytest.raises(BinaryUpdateError, match="readable"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_an_unknown_archive_format_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path)
    archive = tmp_path / "QuickFile-0.21.93-linux-x86_64.rar"
    archive.write_bytes(b"not used")

    with pytest.raises(BinaryUpdateError, match="format|archive"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )


def test_a_renamed_installation_is_rejected(tmp_path):
    root, _executable = make_install(tmp_path)
    renamed = tmp_path / "QuickFile-renamed"
    root.rename(renamed)
    archive = make_tar(tmp_path, linux_payload)

    with pytest.raises(BinaryUpdateError, match="installation"):
        stage_binary_update(
            archive, "0.21.93", install_root=renamed, system="Linux"
        )


def test_a_backup_failure_removes_the_staging_directory(
    tmp_path, monkeypatch
):
    root, _executable = make_install(tmp_path)
    archive = make_tar(tmp_path, linux_payload)

    def fail_copy(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.binary_update.shutil.copytree", fail_copy)

    with pytest.raises(BinaryUpdateError, match="backup"):
        stage_binary_update(
            archive, "0.21.93", install_root=root, system="Linux"
        )

    assert not list(tmp_path.glob(".quickfile-update-*"))


def test_the_staging_directory_cannot_be_inside_the_installation(tmp_path):
    root, _executable = make_install(tmp_path)
    archive = make_tar(tmp_path, linux_payload)

    with pytest.raises(BinaryUpdateError, match="staging"):
        stage_binary_update(
            archive,
            "0.21.93",
            install_root=root,
            system="Linux",
            staging_parent=root,
        )

    assert not list(root.glob(".quickfile-update-*"))
