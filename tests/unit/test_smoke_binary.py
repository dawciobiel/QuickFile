# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The release workflow must fail when a binary cannot draw its window.

The tests use tiny executable scripts instead of a real Qt build: they verify
success detection, early exits and timeouts without starting PyQt.
"""

import os
import sys
import time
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


class FakeProcess:
    pid = 1234

    def __init__(self):
        self.terminated = False
        self.waited = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.waited = True
        return 0


def test_windows_cleanup_kills_the_whole_process_tree(monkeypatch):
    calls = []
    process = FakeProcess()
    monkeypatch.setattr(smoke_binary.os, "name", "nt")
    monkeypatch.setattr(
        smoke_binary.subprocess,
        "run",
        lambda args, **kwargs: calls.append(args),
    )

    smoke_binary._stop(process)

    assert calls == [["taskkill", "/F", "/T", "/PID", "1234"]]
    assert process.waited


def test_windows_cleanup_falls_back_to_terminate(monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(smoke_binary.os, "name", "nt")

    def unavailable(*args, **kwargs):
        raise OSError("taskkill is missing")

    monkeypatch.setattr(smoke_binary.subprocess, "run", unavailable)

    smoke_binary._stop(process)

    assert process.terminated
    assert process.waited


@pytest.mark.skipif(
    os.name == "nt", reason="POSIX process groups are used for cleanup"
)
def test_stopping_the_binary_also_stops_plugin_processes(tmp_path, monkeypatch):
    pid_file = tmp_path / "plugin.pid"
    monkeypatch.setenv("QUICKFILE_TEST_PID_FILE", str(pid_file))
    path = executable(
        tmp_path,
        "\n".join(
            [
                "import os, subprocess, sys, time",
                "child = subprocess.Popen(",
                "    [sys.executable, '-c', 'import time; time.sleep(30)']",
                ")",
                "open(os.environ['QUICKFILE_TEST_PID_FILE'], 'w').write(",
                "    str(child.pid)",
                ")",
                "time.sleep(30)",
            ]
        ),
    )

    with pytest.raises(smoke_binary.SmokeError, match="did not reach"):
        smoke_binary.smoke(path, timeout=1.0)

    pid = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the plugin process survived the smoke test")
