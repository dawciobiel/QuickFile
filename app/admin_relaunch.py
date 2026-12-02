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
import tempfile
import time

# pkexec clears the environment. Without these variables the elevated
# instance cannot reach the user's display server or D-Bus session.
SESSION_ENVIRONMENT = (
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "QT_QPA_PLATFORM",
    # The elevated instance must resolve the same acknowledgement directory.
    "TMPDIR",
)

WINDOWS_SHELL_SUCCESS_MINIMUM = 32

# The elevated instance writes this file after its window is shown. The
# original instance waits for it instead of closing blindly: pkexec can be
# cancelled or the elevated process can crash before Qt starts.
RELAUNCH_ACK_ARGUMENT = "--relaunch-ack="
RELAUNCH_ACK_PREFIX = "quickfile-relaunch-"
RELAUNCH_ACK_SUFFIX = ".ack"
# The elevated process owns the file and removes it after the launching
# instance had enough time to read it.
RELAUNCH_ACK_LIFETIME_MS = 60_000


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


def create_ack_path(pid=None):
    """Return a unique acknowledgement file in the system temporary dir."""
    pid = os.getpid() if pid is None else pid
    name = f"{RELAUNCH_ACK_PREFIX}{pid}-{time.time_ns()}{RELAUNCH_ACK_SUFFIX}"
    return os.path.join(tempfile.gettempdir(), name)


def is_valid_ack_path(path):
    """Only accept the file names ``create_ack_path`` produces.

    The elevated instance must never be talked into truncating an arbitrary
    file through the ``--relaunch-ack`` argument.
    """
    if not path or not os.path.isabs(path):
        return False
    if os.path.dirname(path) != tempfile.gettempdir():
        return False
    name = os.path.basename(path)
    return name.startswith(RELAUNCH_ACK_PREFIX) and name.endswith(
        RELAUNCH_ACK_SUFFIX
    )


def extract_ack_path(argv):
    """Split ``--relaunch-ack=...`` from the command line."""
    ack_path = None
    remaining = []
    for argument in argv:
        if argument.startswith(RELAUNCH_ACK_ARGUMENT):
            ack_path = argument[len(RELAUNCH_ACK_ARGUMENT) :]
        else:
            remaining.append(argument)
    return ack_path, remaining


def write_ack(path, pid=None):
    """Acknowledge a successful start; never overwrite an existing file."""
    if not is_valid_ack_path(path):
        return False
    pid = os.getpid() if pid is None else pid
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            # The elevated process creates the file as root, while the
            # original instance runs as the desktop user and must read it.
            # ``fchmod`` also bypasses a restrictive root umask; Windows has
            # no such call and does not use the acknowledgement.
            if hasattr(os, "fchmod"):
                os.fchmod(handle, 0o644)
            os.write(handle, str(pid).encode("ascii"))
        finally:
            os.close(handle)
        return True
    except OSError:
        return False


def remove_ack(path):
    """Delete an acknowledgement file, ignoring an already removed one."""
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def read_ack_pid(path):
    """Return the pid stored in an acknowledgement file, or ``None``."""
    try:
        with open(path, encoding="ascii") as stream:
            return int(stream.read().strip())
    except (OSError, ValueError):
        return None


def read_log_tail(path, limit=4000):
    """Return the end of a relaunch log for the error dialog."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            text = stream.read()
    except OSError:
        return ""
    return text[-limit:].strip()


def uses_startup_ack(platform_name=None):
    """ShellExecuteW gives no process handle, so Windows cannot be monitored."""
    return (platform_name or platform.system()) != "Windows"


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
    extra_args=(),
    log_path=None,
    popen=subprocess.Popen,
    which=shutil.which,
    shell_execute=None,
):
    """Start a second QuickFile instance with administrator rights.

    Returns the launcher process on platforms that can be monitored, or
    ``None`` on Windows. Raises ``AdminRelaunchError`` when the platform is
    unsupported or the launcher cannot start.

    ``log_path`` receives the launcher's stdout and stderr so a failed start
    can be reported instead of disappearing. ``extra_args`` are appended to
    the QuickFile command line (the acknowledgement flag).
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
    args = [*args, *extra_args]

    if platform_name == "Windows":
        shell_execute = shell_execute or _windows_shell_execute
        result = shell_execute(program, windows_arguments(args))
        if not result or result <= WINDOWS_SHELL_SUCCESS_MINIMUM:
            raise AdminRelaunchError(
                "launch-failed", f"ShellExecuteW returned {result}."
            )
        return None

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

    log_handle = _open_log(log_path)
    try:
        if log_handle is None:
            process = popen(command)
        else:
            process = popen(
                command, stdout=log_handle, stderr=subprocess.STDOUT
            )
    except OSError as error:
        raise AdminRelaunchError("launch-failed", str(error)) from error
    finally:
        if log_handle is not None:
            log_handle.close()
    return process


def _open_log(log_path):
    if not log_path:
        return None
    try:
        directory = os.path.dirname(log_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        return open(log_path, "wb")
    except OSError:
        return None


def _windows_shell_execute(executable, arguments):
    import ctypes

    return ctypes.windll.shell32.ShellExecuteW(
        None, "runas", executable, arguments, None, 1
    )
