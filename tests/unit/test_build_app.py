# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The PyInstaller build command bundles every runtime directory.

A binary without ``ui/``, ``resources/`` or ``plugins/`` starts but cannot
draw dialogs, load themes or run bundled operations. The command is built here
so those requirements can be tested without running PyInstaller.
"""

import os
import subprocess
import sys

import pytest

from scripts.package_builder import build_app


def make_project(root, directories=("ui", "resources", "plugins")):
    for name in directories:
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "main.py").write_text("")
    return root


def data_arguments(command):
    return [
        command[index + 1]
        for index, value in enumerate(command)
        if value == "--add-data"
    ]


def test_the_command_bundles_ui_resources_and_plugins(tmp_path):
    root = make_project(tmp_path)

    command = build_app.build_command(project_root=root)

    expected = {
        f"{root / 'ui'}{os.pathsep}ui",
        f"{root / 'resources'}{os.pathsep}resources",
        f"{root / 'plugins'}{os.pathsep}plugins",
    }
    assert set(data_arguments(command)) == expected


def test_the_command_includes_the_multimedia_hidden_import(tmp_path):
    root = make_project(tmp_path)

    command = build_app.build_command(project_root=root)

    assert "--hidden-import=PyQt6.QtMultimedia" in command


def test_the_command_includes_modules_used_by_bundled_plugins(tmp_path):
    root = make_project(tmp_path)

    command = build_app.build_command(project_root=root)

    for module in ("utils.encoding", "utils.icon_manager", "utils.win_paths", "pygments.lexers", "py7zr"):
        assert f"--hidden-import={module}" in command


def test_onedir_is_the_default_and_onefile_is_opt_in(tmp_path):
    root = make_project(tmp_path)

    default = build_app.build_command(project_root=root)
    single = build_app.build_command(project_root=root, onefile=True)

    assert "--onedir" in default
    assert "--onefile" not in default
    assert "--onefile" in single
    assert "--onedir" not in single


def test_a_missing_data_directory_is_refused(tmp_path):
    root = make_project(tmp_path, directories=("ui",))

    with pytest.raises(build_app.BuildError, match="resources"):
        build_app.build_command(project_root=root)


def test_the_command_ends_with_the_entry_point(tmp_path):
    root = make_project(tmp_path)

    command = build_app.build_command(project_root=root)

    assert command[-1] == str(root / "main.py")
    assert command[0:3] == [sys.executable, "-m", "PyInstaller"]


def test_dry_run_prints_the_command_without_building(tmp_path, monkeypatch, capsys):
    root = make_project(tmp_path)
    monkeypatch.setattr(build_app, "PROJECT_ROOT", root)
    calls = []
    monkeypatch.setattr(
        build_app.subprocess, "check_call", lambda command: calls.append(command)
    )

    exit_code = build_app.main(["--dry-run"])

    assert exit_code == 0
    assert calls == []
    assert "--onedir" in capsys.readouterr().out


def test_main_runs_pyinstaller(tmp_path, monkeypatch):
    root = make_project(tmp_path)
    monkeypatch.setattr(build_app, "PROJECT_ROOT", root)
    calls = []
    monkeypatch.setattr(
        build_app.subprocess, "check_call", lambda command: calls.append(command)
    )

    exit_code = build_app.main([])

    assert exit_code == 0
    assert len(calls) == 1
    assert calls[0][-1] == str(root / "main.py")


def test_a_failed_build_returns_one(tmp_path, monkeypatch, capsys):
    root = make_project(tmp_path)
    monkeypatch.setattr(build_app, "PROJECT_ROOT", root)

    def fail(command):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(build_app.subprocess, "check_call", fail)

    exit_code = build_app.main([])

    assert exit_code == 1
    assert "failed" in capsys.readouterr().out.lower()
