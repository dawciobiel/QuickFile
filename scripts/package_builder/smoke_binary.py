# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Start a built QuickFile binary and verify that it reached the main window.

The release workflow runs this against every platform archive. It uses the
offscreen Qt platform and a temporary home directory, waits for the theme log
line, then stops the process. A binary that exits early, cannot import a
module or misses a bundled resource fails before anything is published.

Specification: ``BUILDING.md``.
"""

import argparse
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional

READY_MARKER = "Applied theme"
STOP_TIMEOUT_SECONDS = 5.0
DIAGNOSTIC_LIMIT = 4000


class SmokeError(Exception):
    """Raised when a built binary does not start correctly."""


def reached_main_window(log_path: Path) -> bool:
    """Return whether the application logged that it applied a theme."""
    try:
        return READY_MARKER in log_path.read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return False


def _stop(process: subprocess.Popen) -> None:
    """Stop the binary and any sandboxed plugin processes it started."""
    if process.poll() is None:
        if os.name == "nt":
            # ``terminate`` only kills the main process. Sandboxed plugins are
            # separate processes, so remove the whole tree.
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except OSError:
                process.terminate()
        else:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    try:
        process.wait(timeout=STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=STOP_TIMEOUT_SECONDS)


def _output(output_path: Path) -> str:
    try:
        text = output_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-DIAGNOSTIC_LIMIT:]


def smoke(executable, timeout: float = 20.0) -> None:
    """Start ``executable`` until it reaches the main window."""
    path = Path(executable).resolve()
    if not path.is_file():
        raise SmokeError(f"Binary not found: {path}")

    with tempfile.TemporaryDirectory(prefix="quickfile-smoke-") as scratch:
        root = Path(scratch)
        home = root / "home"
        home.mkdir()
        output_path = root / "binary.out"
        log_path = root / "logs" / "main.log"

        environment = os.environ.copy()
        environment["QT_QPA_PLATFORM"] = "offscreen"
        environment["HOME"] = str(home)
        environment["USERPROFILE"] = str(home)

        with open(output_path, "wb", buffering=0) as output:
            process = subprocess.Popen(
                [str(path)],
                cwd=root,
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
            )
            try:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    if reached_main_window(log_path):
                        return
                    code = process.poll()
                    if code is not None:
                        raise SmokeError(
                            "Binary exited with code "
                            f"{code} before the main window.\n"
                            f"{_output(output_path)}"
                        )
                    time.sleep(0.1)
                raise SmokeError(
                    f"Binary did not reach the main window in {timeout:g}s.\n"
                    f"{_output(output_path)}"
                )
            finally:
                _stop(process)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/package_builder/smoke_binary.py",
        description="Check that a built QuickFile binary reaches its window.",
    )
    parser.add_argument(
        "--executable", required=True, help="Path to the built executable."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Seconds to wait for the main window.",
    )
    arguments = parser.parse_args(argv)

    try:
        smoke(arguments.executable, timeout=arguments.timeout)
    except (SmokeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print("Binary started and applied a theme.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
