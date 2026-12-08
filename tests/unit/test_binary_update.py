# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""A downloaded binary update is unpacked next to the running installation.

Staging never touches the running installation. It validates every archive
member, extracts the payload into a hidden directory and copies the current
installation there as a backup. A small helper process then swaps the
directories after QuickFile exits and restarts the new build.

Specification: ``docs/architecture/update-check.md``.
"""

import io
import json
import os
import stat
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

from app.binary_update import (
    APPLY_UPDATE_ARGUMENT,
    PARENT_PID_ARGUMENT,
    PARENT_START_ARGUMENT,
    BinaryUpdateError,
    apply_staged_update,
    binary_install_root,
    cleanup_staged_updates,
    launch_apply_helper,
    run_apply_command,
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


def staged_update(tmp_path, system="Linux"):
    root, _executable = make_install(tmp_path, system)
    if system == "Windows":
        archive = make_zip(tmp_path, windows_payload)
    elif system == "Darwin":
        archive = make_tar(tmp_path, macos_payload, MACOS_ARCHIVE)
    else:
        archive = make_tar(tmp_path, linux_payload)
    staged = stage_binary_update(
        archive, "0.21.94", install_root=root, system=system
    )
    return staged, root


def read_manifest(staged):
    path = staged.staging_root / "staged.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_staged_update_replaces_the_installation_and_restarts(tmp_path):
    staged, root = staged_update(tmp_path)
    launched = []

    applied = apply_staged_update(
        staged.staging_root,
        launcher=lambda executable, system, install_root: launched.append(
            (Path(executable), system, Path(install_root))
        ),
        retry_delay=0,
    )

    assert applied == root / "QuickFile"
    assert (root / "QuickFile").read_bytes() == b"new"
    assert (root / "_internal" / "new.txt").read_text(encoding="utf-8") == "new"
    assert not (root / "resources" / "old.txt").exists()
    assert launched == [(root / "QuickFile", "linux", root)]
    assert read_manifest(staged)["state"] == "applied"
    assert not (staged.staging_root / "previous").exists()
    assert (
        staged.backup_root / "QuickFile"
    ).read_bytes() == b"old executable"


def test_a_staged_macos_bundle_is_replaced_as_a_whole(tmp_path):
    staged, root = staged_update(tmp_path, "Darwin")
    launched = []

    apply_staged_update(
        staged.staging_root,
        launcher=lambda executable, system, install_root: launched.append(
            (Path(executable), system, Path(install_root))
        ),
        retry_delay=0,
    )

    executable = root / "Contents" / "MacOS" / "QuickFile"
    assert launched == [(executable, "macos", root)]
    assert executable.read_bytes() == b"new"
    assert not (root / "Contents" / "Resources" / "old.txt").exists()
    assert (root / "Contents" / "Frameworks" / "plugins").is_symlink()


def test_a_staged_windows_update_is_applied_from_a_zip(tmp_path):
    staged, root = staged_update(tmp_path, "Windows")

    apply_staged_update(
        staged.staging_root,
        launcher=lambda *args: None,
        retry_delay=0,
    )

    assert (root / "QuickFile.exe").read_bytes() == b"new"
    assert (root / "_internal" / "new.txt").read_text(encoding="utf-8") == "new"


def test_applying_without_a_restart_only_moves_the_files(tmp_path):
    staged, root = staged_update(tmp_path)
    launched = []

    apply_staged_update(
        staged.staging_root,
        launcher=lambda *args: launched.append(args),
        restart=False,
        retry_delay=0,
    )

    assert launched == []
    assert (root / "QuickFile").read_bytes() == b"new"


def test_a_failed_payload_move_restores_the_current_installation(
    tmp_path, monkeypatch
):
    staged, root = staged_update(tmp_path)
    real_replace = os.replace

    def fail_payload(source, target):
        if Path(source) == staged.payload_root:
            raise OSError("busy")
        return real_replace(source, target)

    monkeypatch.setattr("app.binary_update.os.replace", fail_payload)

    with pytest.raises(BinaryUpdateError, match="into place"):
        apply_staged_update(
            staged.staging_root,
            launcher=lambda *args: None,
            retry_delay=0,
            retry_attempts=1,
        )

    assert (root / "QuickFile").read_bytes() == b"old executable"
    assert (root / "resources" / "old.txt").read_text(encoding="utf-8") == "old"
    assert (
        staged.staging_root / "payload" / "QuickFile" / "QuickFile"
    ).read_bytes() == b"new"
    assert read_manifest(staged)["state"] == "staged"


def test_a_failed_restart_rolls_the_installation_back(tmp_path):
    staged, root = staged_update(tmp_path)
    launched = []

    def launcher(executable, system, install_root):
        launched.append(Path(executable))
        if len(launched) == 1:
            raise OSError("cannot start")
        return None

    with pytest.raises(BinaryUpdateError, match="could not be started"):
        apply_staged_update(
            staged.staging_root, launcher=launcher, retry_delay=0
        )

    assert (root / "QuickFile").read_bytes() == b"old executable"
    assert (root / "resources" / "old.txt").read_text(encoding="utf-8") == "old"
    assert (
        staged.staging_root / "payload" / "QuickFile" / "QuickFile"
    ).read_bytes() == b"new"
    assert read_manifest(staged)["state"] == "staged"
    assert launched == [root / "QuickFile", root / "QuickFile"]


def test_applying_without_staged_metadata_is_rejected(tmp_path):
    staging = tmp_path / ".quickfile-update-0.21.94-broken"
    staging.mkdir()

    with pytest.raises(BinaryUpdateError, match="metadata"):
        apply_staged_update(staging, launcher=lambda *args: None)


def test_a_manifest_outside_the_staging_parent_is_rejected(tmp_path):
    staged, _root = staged_update(tmp_path)
    elsewhere = tmp_path / "elsewhere" / "QuickFile"
    elsewhere.mkdir(parents=True)
    manifest = read_manifest(staged)
    manifest["install_root"] = str(elsewhere)
    (staged.staging_root / "staged.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    with pytest.raises(BinaryUpdateError, match="belong|installation"):
        apply_staged_update(staged.staging_root, launcher=lambda *args: None)


def test_the_helper_runs_from_the_backup_copy(tmp_path):
    staged, _root = staged_update(tmp_path)
    calls = {}

    class Process:
        pid = 1

    def fake_popen(args, **kwargs):
        calls["args"] = list(args)
        calls["kwargs"] = kwargs
        return Process()

    process = launch_apply_helper(
        staged,
        popen=fake_popen,
        parent_pid=4321,
        parent_start_time=99.5,
        working_directory="/tmp/work",
    )

    assert process.pid == 1
    assert calls["args"][0] == str(staged.backup_root / "QuickFile")
    assert APPLY_UPDATE_ARGUMENT in calls["args"]
    assert str(staged.staging_root) in calls["args"]
    assert PARENT_PID_ARGUMENT in calls["args"]
    assert "4321" in calls["args"]
    assert PARENT_START_ARGUMENT in calls["args"]
    assert "99.5" in calls["args"]
    assert "/tmp/work" in calls["args"]
    assert calls["kwargs"]["close_fds"] is True
    assert calls["kwargs"]["cwd"] == str(staged.staging_root)


def test_the_macos_helper_uses_the_executable_inside_the_bundle(tmp_path):
    staged, _root = staged_update(tmp_path, "Darwin")
    calls = {}

    def fake_popen(args, **kwargs):
        calls["args"] = list(args)
        return object()

    launch_apply_helper(
        staged, popen=fake_popen, parent_pid=1, parent_start_time=None
    )

    assert calls["args"][0] == str(
        staged.backup_root / "Contents" / "MacOS" / "QuickFile"
    )


def test_the_helper_waits_for_the_running_process_then_applies(tmp_path):
    staged, _root = staged_update(tmp_path)
    events = []

    def wait(pid, create_time):
        events.append(("wait", pid, create_time))

    def apply(staging_root, **kwargs):
        events.append(("apply", Path(staging_root), kwargs))

    code = run_apply_command(
        [
            "QuickFile",
            APPLY_UPDATE_ARGUMENT,
            str(staged.staging_root),
            PARENT_PID_ARGUMENT,
            "77",
            PARENT_START_ARGUMENT,
            "123.5",
        ],
        wait_for_exit=wait,
        apply=apply,
    )

    assert code == 0
    assert events[0] == ("wait", 77, 123.5)
    assert events[1][0] == "apply"
    assert events[1][1] == staged.staging_root


def test_the_helper_reports_an_apply_failure(tmp_path):
    staged, _root = staged_update(tmp_path)
    notified = []

    def apply(staging_root, **kwargs):
        raise BinaryUpdateError("disk full")

    code = run_apply_command(
        [
            "QuickFile",
            APPLY_UPDATE_ARGUMENT,
            str(staged.staging_root),
            PARENT_PID_ARGUMENT,
            "77",
        ],
        wait_for_exit=lambda *args: None,
        apply=apply,
        notify=notified.append,
    )

    assert code == 1
    assert "disk full" in notified[0]
    log = (staged.staging_root / "apply-error.txt").read_text(encoding="utf-8")
    assert "disk full" in log


def test_cleanup_removes_applied_staging_but_keeps_manual_updates(tmp_path):
    applied = tmp_path / ".quickfile-update-0.21.94-applied"
    applied.mkdir()
    (applied / "staged.json").write_text(
        json.dumps({"state": "applied"}), encoding="utf-8"
    )
    manual = tmp_path / ".quickfile-update-0.21.94-manual"
    manual.mkdir()
    (manual / "staged.json").write_text(
        json.dumps({"state": "staged"}), encoding="utf-8"
    )
    unrelated = tmp_path / "QuickFile"
    unrelated.mkdir()

    removed = cleanup_staged_updates(parent=tmp_path)

    assert removed == [applied]
    assert not applied.exists()
    assert manual.exists()
    assert unrelated.exists()


def test_cleanup_removes_old_incomplete_staging_directories(tmp_path):
    old = tmp_path / ".quickfile-update-0.21.94-crashed"
    old.mkdir()
    recent = tmp_path / ".quickfile-update-0.21.94-running"
    recent.mkdir()
    now = time.time()
    os.utime(old, (now - 3 * 24 * 3600, now - 3 * 24 * 3600))

    removed = cleanup_staged_updates(parent=tmp_path, now=now)

    assert removed == [old]
    assert not old.exists()
    assert recent.exists()


def test_a_malformed_manifest_is_treated_as_stale(tmp_path):
    broken = tmp_path / ".quickfile-update-0.21.94-broken"
    broken.mkdir()
    (broken / "staged.json").write_text("{not json", encoding="utf-8")

    removed = cleanup_staged_updates(parent=tmp_path)

    assert removed == [broken]
    assert not broken.exists()
