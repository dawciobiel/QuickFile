# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote paths must never be checked against the local filesystem."""

import pytest

from app.action_logger import ActionLogger


@pytest.fixture
def action_logger(tmp_path):
    logger = ActionLogger(log_dir=str(tmp_path))
    logger.path_map = {}
    logger.file_counter = 0
    logger.dir_counter = 0
    return logger


def test_remote_string_is_kept_without_touching_local_paths(
    action_logger, mocker
):
    mocker.patch("os.path.exists", side_effect=AssertionError("local os"))
    mocker.patch("pathlib.Path.is_dir", side_effect=AssertionError("local path"))

    assert action_logger._anonymize_params(
        {"path": "ftp://Work/pub/script.sh", "caption": "ftp://Host/file"}
    ) == {
        "path": "ftp://Work/pub/script.sh",
        "caption": "ftp://Host/file",
    }


def test_remote_list_items_are_kept_without_touching_local_paths(
    action_logger, mocker
):
    mocker.patch("os.path.exists", side_effect=AssertionError("local os"))

    assert action_logger._anonymize_params(
        {"paths": ["ftp://Work/pub", "sftp://Host/tmp"]}
    ) == {"paths": ["ftp://Work/pub", "sftp://Host/tmp"]}


def test_local_paths_are_still_anonymized(action_logger, tmp_path):
    local_file = tmp_path / "document.txt"
    local_file.write_text("data")

    result = action_logger._anonymize_params({"path": str(local_file)})

    assert result["path"] != str(local_file)
    assert result["path"].endswith("file_1.txt")
