# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Local synchronization, filters, conflicts and deletion snapshots."""

import json
import os
import stat

import pytest

from app.remote.sync_state import SyncStateStore
from file_operations.directory_synchronizer import (
    DirectorySynchronizer,
    DirectorySynchronizerError,
)


def _write(path, text, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _sync(tmp_path, left, right, options=None, **kwargs):
    store_path = tmp_path / "state.json"
    synchronizer = DirectorySynchronizer(
        state_store=SyncStateStore(str(store_path))
    )
    return synchronizer.synchronize(
        str(left), str(right), options or {}, **kwargs
    ), synchronizer


def test_one_way_left_to_right_copies_files_and_directories(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "top.txt", "top", mtime=1_600_000_000)
    _write(left / "nested" / "inner.txt", "inner", mtime=1_600_000_010)

    result, _synchronizer = _sync(tmp_path, left, right)

    assert "successfully" in result
    assert (right / "top.txt").read_text(encoding="utf-8") == "top"
    assert (right / "nested" / "inner.txt").read_text(encoding="utf-8") == "inner"
    assert int((right / "top.txt").stat().st_mtime) == 1_600_000_000
    assert (right / "nested").is_dir()


def test_right_to_left_copies_from_right_to_left(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(right / "from_right.txt", "right")

    _sync(tmp_path, left, right, {"right_to_left": True})

    assert (left / "from_right.txt").read_text(encoding="utf-8") == "right"
    assert (right / "from_right.txt").exists()


def test_include_subdirs_false_copies_only_top_level_files(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "top.txt", "top")
    _write(left / "sub" / "inner.txt", "inner")

    _sync(tmp_path, left, right, {"include_subdirs": False})

    assert (right / "top.txt").exists()
    assert not (right / "sub").exists()


def test_filters_include_exclude_hidden_and_size(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "keep.txt", "123456")
    _write(left / "skip.md", "123456")
    _write(left / "sub" / "keep2.txt", "123456")
    _write(left / "sub" / "skip2.md", "123456")
    _write(left / ".hidden", "123456")
    _write(left / ".secret" / "inside.txt", "123456")
    _write(left / "small.txt", "1")
    _write(left / "large.txt", "x" * 100)

    _sync(
        tmp_path,
        left,
        right,
        {
            "include_patterns": "*.txt",
            "exclude_patterns": "large.txt, *.md",
            "exclude_hidden": True,
            "min_size": 5,
            "max_size": 50,
        },
    )

    assert (right / "keep.txt").exists()
    assert (right / "sub" / "keep2.txt").exists()
    assert not (right / "skip.md").exists()
    assert not (right / "sub" / "skip2.md").exists()
    assert not (right / ".hidden").exists()
    assert not (right / ".secret").exists()
    assert not (right / "small.txt").exists()
    assert not (right / "large.txt").exists()


def test_symbolic_links_are_skipped_and_never_followed(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    target = tmp_path / "outside.txt"
    _write(target, "secret")
    _write(left / "real.txt", "real")
    os.symlink(target, left / "file_link.txt")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    _write(outside_dir / "leak.txt", "leak")
    os.symlink(outside_dir, left / "dir_link")

    _sync(tmp_path, left, right)

    assert (right / "real.txt").exists()
    assert not (right / "file_link.txt").exists()
    assert not (right / "file_link.txt").is_symlink()
    assert not (right / "dir_link").exists()
    assert not (right / "dir_link" / "leak.txt").exists()


def test_by_content_detects_same_size_different_content(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "same.txt", "abcd", mtime=1_600_000_000)
    _write(right / "same.txt", "wxyz", mtime=1_600_000_000)
    _write(left / "equal.txt", "same", mtime=1_600_000_000)
    _write(right / "equal.txt", "same", mtime=1_600_000_100)

    _sync(tmp_path, left, right, {"by_content": False})
    assert (right / "same.txt").read_text(encoding="utf-8") == "wxyz"

    _sync(
        tmp_path,
        left,
        right,
        {"by_content": True, "conflict_policy": "left"},
    )
    assert (right / "same.txt").read_text(encoding="utf-8") == "abcd"


def test_by_content_marks_identical_files_as_equal_despite_mtime(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "same.txt", "same", mtime=1_600_000_000)
    _write(right / "same.txt", "same", mtime=1_600_000_100)

    _sync(tmp_path, left, right, {"by_content": True, "two_way": True})

    assert int((right / "same.txt").stat().st_mtime) == 1_600_000_100


def test_one_way_delete_removes_extra_files_and_directories(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "keep.txt", "keep")
    _write(right / "keep.txt", "keep")
    _write(right / "extra.txt", "extra")
    _write(right / "extra_dir" / "nested.txt", "nested")

    _sync(tmp_path, left, right, {"delete": True})

    assert (right / "keep.txt").exists()
    assert not (right / "extra.txt").exists()
    assert not (right / "extra_dir").exists()


def test_one_way_delete_respects_exclusions(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "keep.txt", "keep")
    _write(right / "keep.txt", "keep")
    _write(right / "extra.txt", "extra")
    _write(right / "cache.tmp", "cache")
    _write(right / "sub" / "secret.tmp", "secret")

    _sync(
        tmp_path,
        left,
        right,
        {"delete": True, "exclude_patterns": "*.tmp"},
    )

    assert not (right / "extra.txt").exists()
    assert (right / "cache.tmp").exists()
    assert (right / "sub" / "secret.tmp").exists()


def test_two_way_copies_both_sides(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "left.txt", "left")
    _write(right / "right.txt", "right")

    _sync(tmp_path, left, right, {"two_way": True})

    assert (right / "left.txt").read_text(encoding="utf-8") == "left"
    assert (left / "right.txt").read_text(encoding="utf-8") == "right"


@pytest.mark.parametrize(
    "policy, expected",
    [
        ("newer", "left-new"),
        ("left", "left-old"),
        ("right", "right-old"),
        ("skip", None),
    ],
)
def test_two_way_conflict_policies(tmp_path, policy, expected):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    if policy == "newer":
        _write(left / "conflict.txt", "left-new", mtime=1_600_000_200)
        _write(right / "conflict.txt", "right-old", mtime=1_600_000_100)
    else:
        _write(left / "conflict.txt", "left-old", mtime=1_600_000_100)
        _write(right / "conflict.txt", "right-old", mtime=1_600_000_200)

    _sync(
        tmp_path,
        left,
        right,
        {"two_way": True, "conflict_policy": policy},
    )

    if expected is None:
        assert (left / "conflict.txt").read_text(encoding="utf-8") == "left-old"
        assert (right / "conflict.txt").read_text(encoding="utf-8") == "right-old"
    else:
        assert (left / "conflict.txt").read_text(encoding="utf-8") == expected
        assert (right / "conflict.txt").read_text(encoding="utf-8") == expected


def test_two_way_delete_uses_snapshot_to_propagate_deletion(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "keep.txt", "keep")
    _write(left / "remove_me.txt", "remove")
    options = {"two_way": True, "delete": True}

    _sync(tmp_path, left, right, options)
    assert (right / "remove_me.txt").exists()

    (right / "remove_me.txt").unlink()
    _sync(tmp_path, left, right, options)

    assert not (left / "remove_me.txt").exists()
    assert (left / "keep.txt").exists()
    assert (right / "keep.txt").exists()


def test_two_way_without_snapshot_treats_one_sided_file_as_new(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "only_left.txt", "new")

    _sync(
        tmp_path,
        left,
        right,
        {"two_way": True, "delete": True},
    )

    assert (right / "only_left.txt").read_text(encoding="utf-8") == "new"


def test_two_way_modification_beats_deletion(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "file.txt", "initial", mtime=1_600_000_000)
    options = {"two_way": True, "delete": True, "conflict_policy": "newer"}

    _sync(tmp_path, left, right, options)
    (right / "file.txt").unlink()
    _write(left / "file.txt", "modified", mtime=1_600_000_200)
    _sync(tmp_path, left, right, options)

    assert (right / "file.txt").read_text(encoding="utf-8") == "modified"
    assert (left / "file.txt").read_text(encoding="utf-8") == "modified"


def test_two_way_delete_wins_when_that_side_is_preferred(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "file.txt", "initial", mtime=1_600_000_000)
    options = {"two_way": True, "delete": True, "conflict_policy": "right"}

    _sync(tmp_path, left, right, options)
    (right / "file.txt").unlink()
    _write(left / "file.txt", "modified", mtime=1_600_000_200)
    _sync(tmp_path, left, right, options)

    assert not (left / "file.txt").exists()
    assert not (right / "file.txt").exists()


def test_two_way_delete_propagates_deleted_directories(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "folder" / "file.txt", "value")
    options = {"two_way": True, "delete": True}

    _sync(tmp_path, left, right, options)
    assert (right / "folder" / "file.txt").exists()

    (right / "folder" / "file.txt").unlink()
    (right / "folder").rmdir()
    _sync(tmp_path, left, right, options)

    assert not (left / "folder").exists()


def test_invalid_roots_and_options_raise(tmp_path):
    left = tmp_path / "left"
    left.mkdir()
    sub = left / "sub"
    sub.mkdir()
    synchronizer = DirectorySynchronizer(
        state_store=SyncStateStore(str(tmp_path / "state.json"))
    )

    with pytest.raises(DirectorySynchronizerError):
        synchronizer.synchronize(str(left), str(sub), {})
    with pytest.raises(DirectorySynchronizerError):
        synchronizer.synchronize(
            str(left), str(tmp_path / "missing"), {}
        )
    with pytest.raises(DirectorySynchronizerError):
        synchronizer.synchronize(
            str(left), str(tmp_path / "other"), {"conflict_policy": "bad"}
        )
    with pytest.raises(DirectorySynchronizerError):
        synchronizer.synchronize(
            str(left),
            str(tmp_path / "other"),
            {"min_size": 10, "max_size": 5},
        )


def test_cancellation_stops_before_copying(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "file.txt", "value")

    class _Cancelled:
        is_cancelled = True

        def wait_if_paused(self):
            return None

    synchronizer = DirectorySynchronizer(
        state_store=SyncStateStore(str(tmp_path / "state.json"))
    )
    with pytest.raises(DirectorySynchronizerError):
        synchronizer.synchronize(
            str(left), str(right), {}, task_context=_Cancelled()
        )
    assert not (right / "file.txt").exists()


def test_progress_reaches_one_hundred(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _write(left / "file.txt", "value")
    progress = []

    _sync(tmp_path, left, right, None, progress_callback=progress.append)

    assert progress
    assert progress[-1] == 100


def test_sync_state_store_writes_private_json_and_sanitizes(tmp_path):
    path = tmp_path / "config" / "sync_state.json"
    store = SyncStateStore(str(path))
    store.save_pair(
        "pair",
        {
            "file.txt": ("file", 5, 1000),
            "../escape": ("file", 1, 1),
            "/absolute": ("file", 1, 1),
            "folder": ("dir", 0, 0),
        },
        {"unknown": ("link", 1, 1)},
    )

    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert "password" not in path.read_text(encoding="utf-8").lower()
    assert set(payload) == {"version", "pairs"}
    pair = store.get_pair("pair")
    assert pair["left"]["file.txt"] == ("file", 5, 1000)
    assert pair["left"]["folder"] == ("dir", 0, 0)
    assert "../escape" not in pair["left"]
    assert "/absolute" not in pair["left"]
    assert pair["right"] == {}
