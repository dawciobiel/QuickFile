# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Privileged relaunch command construction.

Specification: ``docs/architecture/admin-relaunch.md``.
"""

import os
import subprocess

import pytest

from app import admin_relaunch
from app.admin_relaunch import AdminRelaunchError, is_elevated, launch_with_privileges


def test_a_source_checkout_restarts_the_script_with_the_same_arguments():
    executable, args = admin_relaunch.relaunch_target(
        "/usr/bin/python3",
        ["/home/user/QuickFile/main.py", "--open", "/etc"],
        frozen=False,
    )

    assert executable == "/usr/bin/python3"
    assert args == [
        os.path.abspath("/home/user/QuickFile/main.py"),
        "--open",
        "/etc",
    ]


def test_a_frozen_build_restarts_the_binary_without_the_script():
    executable, args = admin_relaunch.relaunch_target(
        "/opt/QuickFile/QuickFile", ["/opt/QuickFile/QuickFile", "--open"], frozen=True
    )

    assert executable == "/opt/QuickFile/QuickFile"
    assert args == ["--open"]


def test_the_linux_command_keeps_the_session_environment():
    command = admin_relaunch.linux_command(
        "/usr/bin/python3",
        ["main.py"],
        {
            "DISPLAY": ":0",
            "XAUTHORITY": "/home/user/.Xauthority",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "PATH": "/usr/bin",
        },
        pkexec="/usr/bin/pkexec",
        env_program="/usr/bin/env",
    )

    assert command == [
        "/usr/bin/pkexec",
        "/usr/bin/env",
        "DISPLAY=:0",
        "XAUTHORITY=/home/user/.Xauthority",
        "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
        "/usr/bin/python3",
        "main.py",
    ]


def test_the_linux_command_skips_unset_session_variables():
    command = admin_relaunch.linux_command(
        "/usr/bin/python3",
        [],
        {"XDG_RUNTIME_DIR": "/run/user/1000", "DISPLAY": ""},
        pkexec="/usr/bin/pkexec",
        env_program="/usr/bin/env",
    )

    assert command == [
        "/usr/bin/pkexec",
        "/usr/bin/env",
        "XDG_RUNTIME_DIR=/run/user/1000",
        "/usr/bin/python3",
    ]


def test_the_linux_command_requires_pkexec():
    with pytest.raises(AdminRelaunchError) as error:
        admin_relaunch.linux_command("python", [], {}, pkexec=None, env_program=None)

    assert error.value.reason == "pkexec-not-found"


def test_linux_launch_spawns_pkexec_without_a_shell():
    popen = _RecordingPopen()
    which = {"pkexec": "/usr/bin/pkexec", "env": "/usr/bin/env"}.get

    launch_with_privileges(
        argv=["main.py"],
        executable="/usr/bin/python3",
        environment={"DISPLAY": ":0"},
        platform_name="Linux",
        frozen=False,
        popen=popen,
        which=which,
    )

    assert popen.commands == [
        [
            "/usr/bin/pkexec",
            "/usr/bin/env",
            "DISPLAY=:0",
            "/usr/bin/python3",
            os.path.abspath("main.py"),
        ]
    ]


def test_linux_launch_reports_a_missing_pkexec():
    with pytest.raises(AdminRelaunchError) as error:
        launch_with_privileges(
            argv=["main.py"],
            executable="/usr/bin/python3",
            platform_name="Linux",
            frozen=False,
            popen=_RecordingPopen(),
            which=lambda _name: None,
        )

    assert error.value.reason == "pkexec-not-found"


def test_linux_launch_reports_a_failed_spawn():
    popen = _RecordingPopen(error=OSError("no such file"))

    with pytest.raises(AdminRelaunchError) as error:
        launch_with_privileges(
            argv=["main.py"],
            executable="/usr/bin/python3",
            platform_name="Linux",
            frozen=False,
            popen=popen,
            which={"pkexec": "pkexec", "env": "env"}.get,
        )

    assert error.value.reason == "launch-failed"


def test_windows_launch_uses_runas_and_reports_success():
    calls = []

    def shell_execute(executable, arguments):
        calls.append((executable, arguments))
        return 42

    launch_with_privileges(
        argv=["C:\\QuickFile\\main.py", "--open", "C:\\My Files"],
        executable="C:\\Python\\python.exe",
        platform_name="Windows",
        frozen=False,
        shell_execute=shell_execute,
    )

    assert calls == [
        (
            "C:\\Python\\python.exe",
            'C:\\QuickFile\\main.py --open "C:\\My Files"',
        )
    ]


def test_windows_launch_reports_a_declined_prompt():
    with pytest.raises(AdminRelaunchError) as error:
        launch_with_privileges(
            argv=["C:\\QuickFile\\main.py"],
            executable="C:\\Python\\python.exe",
            platform_name="Windows",
            frozen=False,
            shell_execute=lambda executable, arguments: 5,
        )

    assert error.value.reason == "launch-failed"


def test_an_unsupported_platform_is_reported():
    with pytest.raises(AdminRelaunchError) as error:
        launch_with_privileges(
            argv=["main.py"],
            executable="python",
            platform_name="Haiku",
            frozen=False,
        )

    assert error.value.reason == "unsupported-platform"


def test_macos_command_asks_for_administrator_privileges():
    command = admin_relaunch.macos_command(
        "/Applications/QuickFile.app/Contents/MacOS/QuickFile", ["--open", "a b"]
    )

    assert command[0] == "osascript"
    assert "with administrator privileges" in command[-1]
    assert "/Applications/QuickFile.app/Contents/MacOS/QuickFile" in command[-1]


@pytest.mark.parametrize(
    "euid,expected", [(0, True), (1000, False), (None, False)]
)
def test_linux_elevation_is_detected_with_geteuid(euid, expected):
    assert is_elevated(platform_name="Linux", geteuid=lambda: euid) is expected


def test_windows_elevation_uses_isuseradmin():
    assert is_elevated(platform_name="Windows", is_user_admin=lambda: True) is True
    assert is_elevated(platform_name="Windows", is_user_admin=lambda: False) is False


def test_extra_arguments_are_appended_to_the_quickfile_command():
    popen = _RecordingPopen()

    launch_with_privileges(
        argv=["main.py"],
        executable="/usr/bin/python3",
        environment={"DISPLAY": ":0"},
        platform_name="Linux",
        frozen=False,
        extra_args=["--relaunch-ack=/tmp/quickfile-relaunch-1.ack"],
        popen=popen,
        which={"pkexec": "pkexec", "env": "env"}.get,
    )

    assert popen.commands[0][-2:] == [
        os.path.abspath("main.py"),
        "--relaunch-ack=/tmp/quickfile-relaunch-1.ack",
    ]


def test_the_launch_returns_the_launcher_process():
    process = object()
    popen = _RecordingPopen(return_value=process)

    result = launch_with_privileges(
        argv=["main.py"],
        executable="/usr/bin/python3",
        platform_name="Linux",
        frozen=False,
        popen=popen,
        which={"pkexec": "pkexec", "env": "env"}.get,
    )

    assert result is process


def test_the_launcher_output_goes_to_the_log_file(tmp_path):
    log_path = tmp_path / "relaunch.log"
    popen = _RecordingPopen()

    launch_with_privileges(
        argv=["main.py"],
        executable="/usr/bin/python3",
        platform_name="Linux",
        frozen=False,
        log_path=str(log_path),
        popen=popen,
        which={"pkexec": "pkexec", "env": "env"}.get,
    )

    assert log_path.exists()
    assert popen.kwargs[0]["stderr"] is subprocess.STDOUT
    assert popen.kwargs[0]["stdout"].closed is True


def test_read_log_tail_returns_the_end_of_the_file(tmp_path):
    log_path = tmp_path / "relaunch.log"
    log_path.write_text("line 1\nline 2\nline 3\n", encoding="utf-8")

    assert admin_relaunch.read_log_tail(str(log_path)) == (
        "line 1\nline 2\nline 3"
    )
    assert admin_relaunch.read_log_tail(str(log_path), limit=8).endswith(
        "line 3"
    )
    assert admin_relaunch.read_log_tail(str(tmp_path / "missing")) == ""


def test_ack_path_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(
        admin_relaunch.tempfile, "gettempdir", lambda: str(tmp_path)
    )
    path = admin_relaunch.create_ack_path(pid=1234)

    assert admin_relaunch.is_valid_ack_path(path)
    assert admin_relaunch.read_ack_pid(path) is None
    # The launching user is not root and must be able to read the file even
    # when root's umask would normally create it as 0600.
    previous_umask = os.umask(0o077)
    try:
        assert admin_relaunch.write_ack(path, pid=1234) is True
    finally:
        os.umask(previous_umask)
    assert admin_relaunch.read_ack_pid(path) == 1234
    assert os.stat(path).st_mode & 0o777 == 0o644
    assert admin_relaunch.write_ack(path, pid=5678) is False
    assert admin_relaunch.remove_ack(path) is True
    assert admin_relaunch.remove_ack(path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/tmp/other.ack",
        "/tmp/quickfile-relaunch-1.txt",
        "quickfile-relaunch-1.ack",
        "",
    ],
)
def test_only_generated_ack_paths_are_accepted(path, monkeypatch):
    monkeypatch.setattr(admin_relaunch.tempfile, "gettempdir", lambda: "/tmp")

    assert admin_relaunch.is_valid_ack_path(path) is False


def test_the_ack_argument_is_removed_from_argv():
    path, remaining = admin_relaunch.extract_ack_path(
        ["main.py", "--relaunch-ack=/tmp/qf.ack", "--open", "/etc"]
    )

    assert path == "/tmp/qf.ack"
    assert remaining == ["main.py", "--open", "/etc"]


def test_windows_cannot_report_a_startup_acknowledgement():
    assert admin_relaunch.uses_startup_ack("Windows") is False
    assert admin_relaunch.uses_startup_ack("Linux") is True


class _RecordingPopen:
    def __init__(self, error=None, return_value=None):
        self.commands = []
        self.kwargs = []
        self.error = error
        self.return_value = return_value

    def __call__(self, command, *args, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        if self.error:
            raise self.error
        return self.return_value
