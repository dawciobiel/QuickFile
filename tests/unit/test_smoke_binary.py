# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The release workflow must fail when a binary cannot draw its window.

The tests use tiny executable scripts instead of a real Qt build: they verify
success detection, early exits and timeouts without starting PyQt.
"""

import sys
from pathlib import Path

import pytest

from scripts.package_builder import smoke_binary


def executable(tmp_path, body):
    path = tmp_path / "fake-quickfile"
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_a_missing_binary_is_refused(tmp_path):
    with pytest.raises(smoke_binary.SmokeError, match="not found"):
        smoke_binary.smoke(tmp_path / "missing", timeout=0.2)


def test_a_binary_that_reaches_the_main_window_succeeds(tmp_path):
    path = executable(
        tmp_path,
        "\n".join(
            [
                "import pathlib, time",
                "logs = pathlib.Path('logs')",
                "logs.mkdir()",
                "(logs / 'main.log').write_text('Applied theme: dark\\n')",
                "time.sleep(30)",
            ]
        ),
    )

    smoke_binary.smoke(path, timeout=5)


def test_an_early_exit_reports_the_code_and_output(tmp_path):
    path = executable(
        tmp_path,
        "\n".join(
            [
                "import sys",
                "print('missing module')",
                "sys.exit(3)",
            ]
        ),
    )

    with pytest.raises(smoke_binary.SmokeError) as error:
        smoke_binary.smoke(path, timeout=5)

    message = str(error.value)
    assert "code 3" in message
    assert "missing module" in message


def test_a_missing_window_times_out(tmp_path):
    path = executable(
        tmp_path,
        "\n".join(["import time", "time.sleep(30)"]),
    )

    with pytest.raises(smoke_binary.SmokeError, match="did not reach"):
        smoke_binary.smoke(path, timeout=0.3)


def test_main_prints_success(tmp_path, capsys):
    path = executable(
        tmp_path,
        "\n".join(
            [
                "import pathlib, time",
                "logs = pathlib.Path('logs')",
                "logs.mkdir()",
                "(logs / 'main.log').write_text('Applied theme: dark\\n')",
                "time.sleep(30)",
            ]
        ),
    )

    exit_code = smoke_binary.main(
        ["--executable", str(path), "--timeout", "5"]
    )

    assert exit_code == 0
    assert "applied a theme" in capsys.readouterr().out


def test_main_reports_failures(tmp_path, capsys):
    exit_code = smoke_binary.main(
        ["--executable", str(tmp_path / "missing"), "--timeout", "0.2"]
    )

    assert exit_code == 1
    assert "not found" in capsys.readouterr().err


def test_reached_main_window_ignores_a_missing_log(tmp_path):
    assert smoke_binary.reached_main_window(Path(tmp_path) / "missing") is False
