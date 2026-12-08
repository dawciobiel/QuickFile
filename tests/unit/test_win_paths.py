# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The Windows path helpers are pure string logic, so they are tested on every
platform. The integration with real long paths runs in the Windows CI job."""

from pathlib import Path

import pytest

from utils import win_paths


def test_non_windows_paths_are_unchanged():
    assert win_paths.extended_path(r"C:\very\long\path", system="Linux") == (
        r"C:\very\long\path"
    )
    assert win_paths.extended_path("/tmp/file", system="Darwin") == "/tmp/file"


def test_a_drive_path_gets_the_extended_prefix():
    assert win_paths.extended_path(
        r"C:\Users\Anna\file.txt", system="Windows"
    ) == r"\\?\C:\Users\Anna\file.txt"


def test_forward_slashes_are_normalised_before_prefixing():
    assert win_paths.extended_path(
        "C:/Users/Anna/file.txt", system="Windows"
    ) == r"\\?\C:\Users\Anna\file.txt"


def test_dot_segments_are_resolved_before_prefixing():
    assert win_paths.extended_path(
        r"C:\Users\Anna\..\Bob\file.txt", system="Windows"
    ) == r"\\?\C:\Users\Bob\file.txt"


def test_a_unc_path_uses_the_unc_prefix():
    assert win_paths.extended_path(
        r"\\server\share\folder\file.txt", system="Windows"
    ) == r"\\?\UNC\server\share\folder\file.txt"


def test_a_unc_share_without_a_trailing_separator_is_extended():
    assert win_paths.extended_path(
        r"\\server\share", system="Windows"
    ) == r"\\?\UNC\server\share"


def test_an_already_extended_path_is_kept():
    path = r"\\?\C:\Users\Anna\file.txt"
    assert win_paths.extended_path(path, system="Windows") == path


def test_an_already_extended_unc_path_is_kept():
    path = r"\\?\UNC\server\share\file.txt"
    assert win_paths.extended_path(path, system="Windows") == path


def test_a_device_path_is_kept():
    path = r"\\.\pipe\QuickFile"
    assert win_paths.extended_path(path, system="Windows") == path


@pytest.mark.parametrize(
    "path",
    [
        r"relative\file.txt",
        r".\file.txt",
        r"..\file.txt",
        "C:file.txt",
        r"\rooted-without-a-drive",
    ],
)
def test_paths_that_cannot_be_extended_are_kept(path):
    assert win_paths.extended_path(path, system="Windows") == path


def test_empty_values_are_kept():
    assert win_paths.extended_path("", system="Windows") == ""
    assert win_paths.extended_path(None, system="Windows") is None


def test_pathlib_paths_are_converted():
    path = Path(r"C:\Users\Anna\file.txt")

    assert win_paths.extended_path(path, system="Windows") == (
        r"\\?\C:\Users\Anna\file.txt"
    )


def test_display_path_removes_the_drive_prefix():
    assert win_paths.display_path(r"\\?\C:\Users\Anna\file.txt") == (
        r"C:\Users\Anna\file.txt"
    )


def test_display_path_removes_the_unc_prefix():
    assert win_paths.display_path(
        r"\\?\UNC\server\share\file.txt"
    ) == r"\\server\share\file.txt"


def test_display_path_keeps_normal_paths():
    assert win_paths.display_path(r"C:\Users\Anna\file.txt") == (
        r"C:\Users\Anna\file.txt"
    )
    assert win_paths.display_path(None) is None


@pytest.mark.parametrize(
    "name",
    [
        "report.txt",
        "CONSOLE",
        "auxiliary",
        "COM10",
        ".gitignore",
        "a" * win_paths.MAX_COMPONENT_LENGTH,
    ],
)
def test_names_windows_accepts_are_allowed(name):
    win_paths.validate_component(name, system="Windows")


@pytest.mark.parametrize(
    "name",
    [
        "CON",
        "con.txt",
        "PRN.log",
        "AUX",
        "NUL.tar.gz",
        "COM1",
        "com9.txt",
        "LPT1",
        "CONIN$",
        "CONOUT$",
        "COM¹.txt",
        "LPT³",
    ],
)
def test_reserved_windows_names_are_rejected(name):
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(name, system="Windows")

    assert error.value.reason == win_paths.RESERVED


@pytest.mark.parametrize("name", [".", ".."])
def test_dot_names_are_rejected(name):
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(name, system="Windows")

    assert error.value.reason == win_paths.RESERVED


@pytest.mark.parametrize("character", list('<>:"/\\|?*'))
def test_forbidden_characters_are_rejected(character):
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(f"file{character}name", system="Windows")

    assert error.value.reason == win_paths.INVALID_CHARACTER


@pytest.mark.parametrize("name", ["a\tb", "a\nb", "a\x00b", "a\x1fb"])
def test_control_characters_are_rejected(name):
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(name, system="Windows")

    assert error.value.reason == win_paths.CONTROL_CHARACTER


@pytest.mark.parametrize("name", ["report.", "report ", "report. "])
def test_trailing_dots_and_spaces_are_rejected(name):
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(name, system="Windows")

    assert error.value.reason == win_paths.TRAILING_DOT_OR_SPACE


def test_a_name_longer_than_255_utf16_units_is_rejected():
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component("a" * 256, system="Windows")

    assert error.value.reason == win_paths.TOO_LONG


def test_the_length_limit_counts_utf16_code_units():
    # A non-BMP character occupies two UTF-16 code units. 127 such characters
    # fit (254 units), 128 do not (256 units).
    valid = "\U0001f600" * 127
    invalid = "\U0001f600" * 128

    win_paths.validate_component(valid, system="Windows")
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component(invalid, system="Windows")

    assert error.value.reason == win_paths.TOO_LONG


def test_empty_names_are_rejected():
    with pytest.raises(win_paths.InvalidWindowsName) as error:
        win_paths.validate_component("", system="Windows")

    assert error.value.reason == win_paths.EMPTY


def test_non_windows_systems_accept_windows_reserved_names():
    win_paths.validate_component("CON", system="Linux")
    win_paths.validate_component("report:2025", system="Linux")


def test_utf16_length_counts_code_units():
    assert win_paths.utf16_length("abc") == 3
    assert win_paths.utf16_length("\U0001f600") == 2
