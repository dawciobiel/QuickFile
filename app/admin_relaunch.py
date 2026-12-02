# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Relaunching QuickFile with elevated privileges.

Specification: ``docs/architecture/admin-relaunch.md``.

The module keeps the platform-specific command construction separate from the
UI so the dialog logic can be tested without spawning a real privileged
process. ``launch_with_privileges`` raises ``AdminRelaunchError`` with a
machine-readable ``reason``; the caller maps it to a translated message.
"""

import ntpath
import os
import platform
import shlex
import shutil
import subprocess
import sys

# pkexec clears the environment. Without these variables the elevated
# instance cannot reach the user's display server or D-Bus session.
SESSION_ENVIRONMENT = (
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "QT_QPA_PLATFORM",
)

WINDOWS_SHELL_SUCCESS_MINIMUM = 32


class AdminRelaunchError(Exception):
    """A privileged relaunch could not be started."""

    def __init__(self, reason, detail=""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def relaunch_target(executable, argv, frozen=False, path_module=os.path):
    """Return the program and arguments for the elevated instance.

    A frozen build already runs the application binary. A source checkout
    runs ``python main.py``, so the script path has to be passed again.
    ``path_module`` lets Windows paths stay Windows paths when the command is
    built on another platform (tests, cross-platform packaging).
    """
    if frozen:
        return executable, list(argv[1:])
    if not argv:
        raise AdminRelaunchError("launch-failed", "Missing application path.")
    return executable, [path_module.abspath(argv[0]), *argv[1:]]


def linux_command(executable, args, environment, pkexec, env_program):
    """Build a ``pkexec`` command that keeps the desktop session variables."""
    if not pkexec:
        raise AdminRelaunchError("pkexec-not-found")
    assignments = [
        f"{name}={environment[name]}"
        for name in SESSION_ENVIRONMENT
        if environment.get(name)
    ]
    command = [pkexec]
    if env_program:
        command.append(env_program)
    command.extend(assignments)
    command.extend([executable, *args])
    return command


def macos_command(executable, args):
    """Build the AppleScript invocation used on macOS."""
    return [
        "osascript",
        "-e",
        "do shell script "
        f"{_applescript_string(shlex.join([executable, *args]))} "
        "with administrator privileges",
    ]


def _applescript_string(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def windows_arguments(args):
    """Quote the arguments for the ``lpParameters`` field of ShellExecuteW."""
    return subprocess.list2cmdline(args)


def is_elevated(platform_name=None, geteuid=None, is_user_admin=None):
    """Return ``True`` when the current process already has admin rights."""
    platform_name = platform_name or platform.system()
    if platform_name == "Windows":
        is_user_admin = is_user_admin or _windows_is_user_admin
        return bool(is_user_admin())

    if geteuid is None:
        geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


def _windows_is_user_admin():
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def launch_with_privileges(
    argv=None,
    executable=None,
    environment=None,
    platform_name=None,
    frozen=None,
    popen=subprocess.Popen,
    which=shutil.which,
    shell_execute=None,
):
    """Start a second QuickFile instance with administrator rights.

    Returns when the process was spawned. Raises ``AdminRelaunchError`` when
    the platform is unsupported or the launcher cannot start.
    """
    argv = list(sys.argv if argv is None else argv)
    executable = executable or sys.executable
    environment = os.environ if environment is None else environment
    platform_name = platform_name or platform.system()
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))

    program, args = relaunch_target(
        executable,
        argv,
        frozen=frozen,
        path_module=ntpath if platform_name == "Windows" else os.path,
    )

    if platform_name == "Windows":
        shell_execute = shell_execute or _windows_shell_execute
        result = shell_execute(program, windows_arguments(args))
        if not result or result <= WINDOWS_SHELL_SUCCESS_MINIMUM:
            raise AdminRelaunchError(
                "launch-failed", f"ShellExecuteW returned {result}."
            )
        return

    if platform_name == "Darwin":
        command = macos_command(program, args)
    elif platform_name == "Linux":
        command = linux_command(
            program,
            args,
            environment,
            pkexec=which("pkexec"),
            env_program=which("env"),
        )
    else:
        raise AdminRelaunchError("unsupported-platform", platform_name)

    try:
        popen(command)
    except OSError as error:
        raise AdminRelaunchError("launch-failed", str(error)) from error


def _windows_shell_execute(executable, arguments):
    import ctypes

    return ctypes.windll.shell32.ShellExecuteW(
        None, "runas", executable, arguments, None, 1
    )
