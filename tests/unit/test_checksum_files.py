# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import pytest

from app.checksum_files import (
    checksum_file_path,
    format_checksum_content,
    write_local_checksum,
)


def test_checksum_file_is_stored_next_to_the_source(tmp_path):
    source = tmp_path / "report.txt"

    assert checksum_file_path(str(source)) == f"{source}.checksum"


def test_single_digest_uses_the_standard_checksum_line():
    assert (
        format_checksum_content({"sha256": "abc123"}, "report.txt")
        == "abc123  report.txt\n"
    )


def test_multiple_digests_are_labelled_and_sorted():
    assert format_checksum_content(
        {"sha256": "def456", "md5": "abc123"}, "report.txt"
    ) == "md5: abc123  report.txt\nsha256: def456  report.txt\n"


def test_write_local_checksum_overwrites_an_existing_file(tmp_path):
    source = tmp_path / "report.txt"
    source.write_text("data", encoding="utf-8")
    target = tmp_path / "report.txt.checksum"
    target.write_text("old content", encoding="utf-8")

    written = write_local_checksum(str(source), {"sha256": "abc123"})

    assert written == str(target)
    assert target.read_text(encoding="utf-8") == "abc123  report.txt\n"


def test_write_local_checksum_reports_a_directory_target(tmp_path):
    source = tmp_path / "report.txt"
    source.write_text("data", encoding="utf-8")
    (tmp_path / "report.txt.checksum").mkdir()

    with pytest.raises(OSError):
        write_local_checksum(str(source), {"sha256": "abc123"})
