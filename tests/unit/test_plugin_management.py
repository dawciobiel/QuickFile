# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Bulk plugin updates reuse the single-plugin updater and never stop early."""

import hashlib
import json
import zipfile

import pytest

from app.plugin_installer import install
from app.plugin_management import PluginManagementService
from app.plugin_state import disable_plugin


PLUGIN_SOURCE = """
from plugins.base import ViewerPlugin
class Viewer(ViewerPlugin):
    def get_name(self): return "Managed Viewer"
    def get_description(self): return "Managed by the bulk update tests"
    def can_view(self, path): return True
    def view_file(self, file_path: str, theme_manager=None, parent=None): pass
"""


class Env:
    def __init__(self, root):
        self.root = root
        self.packages = root / "packages"
        config = root / ".config" / "QuickFile"
        self.dest = config / "plugins-external"
        self.install_dir = config / "plugins"
        self.install_dir.mkdir(parents=True)
        self.feed_dir = root / "feed"


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def make_package(directory, plugin_id, version="1.0.0"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{plugin_id.rsplit('.', 1)[-1]}-{version}.zip"
    metadata = {
        "id": plugin_id,
        "version": version,
        "type": "viewer",
        "name": "Managed Viewer",
        "entry_point": "plugin:Viewer",
    }
    entries = {
        "metadata.json": json.dumps(metadata).encode(),
        "plugin.py": PLUGIN_SOURCE.encode(),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, entries[name])
    return path


def install_version(env, plugin_id, version):
    package = make_package(env.packages, plugin_id, version)
    return install(package, dest=env.dest, install_dir=env.install_dir)


def feed_with(env, plugin_ids, version="1.0.1"):
    packages = []
    for plugin_id in plugin_ids:
        path = make_package(env.feed_dir, plugin_id, version)
        content = path.read_bytes()
        packages.append(
            {
                "id": plugin_id,
                "version": version,
                "file": path.name,
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": len(content),
            }
        )
    env.feed_dir.mkdir(parents=True, exist_ok=True)
    index = env.feed_dir / "plugin-index.json"
    index.write_text(
        json.dumps({"schema_version": 1, "packages": packages}),
        encoding="utf-8",
    )
    return index.as_uri()


def make_service(env, feed):
    return PluginManagementService(
        feed=feed, dest=env.dest, install_dir=env.install_dir
    )


def test_update_all_installs_every_available_update(env):
    install_version(env, "org.example.alpha", "1.0.0")
    install_version(env, "org.example.zeta", "1.0.0")
    service = make_service(
        env, feed_with(env, ["org.example.alpha", "org.example.zeta"])
    )

    result = service.update_all()

    assert result.available == 2
    assert [item.plugin_id for item in result.updated] == [
        "org.example.alpha",
        "org.example.zeta",
    ]
    assert result.failures == ()
    for plugin_id in ("alpha", "zeta"):
        assert (
            env.dest / "org.example" / plugin_id / "1.0.1"
        ).is_dir()
        assert (
            env.dest / "org.example" / plugin_id / "1.0.0"
        ).is_dir()


def test_update_all_skips_plugins_that_are_already_current(env):
    install_version(env, "org.example.alpha", "1.0.0")
    service = make_service(
        env, feed_with(env, ["org.example.alpha"], version="1.0.0")
    )

    result = service.update_all()

    assert result.available == 0
    assert result.updated == ()
    assert result.failures == ()
    assert (
        env.dest / "org.example" / "alpha" / "1.0.0"
    ).is_dir()


def test_update_all_skips_disabled_plugins(env):
    install_version(env, "org.example.alpha", "1.0.0")
    install_version(env, "org.example.zeta", "1.0.0")
    disable_plugin(
        "org.example.zeta",
        destination=env.dest,
        install_dir=env.install_dir,
    )
    service = make_service(
        env, feed_with(env, ["org.example.alpha", "org.example.zeta"])
    )

    result = service.update_all()

    assert result.available == 1
    assert [item.plugin_id for item in result.updated] == [
        "org.example.alpha"
    ]
    assert not (
        env.dest / "org.example" / "zeta.disabled" / "1.0.1"
    ).exists()


def test_a_failure_does_not_stop_the_remaining_updates(env):
    install_version(env, "org.example.alpha", "1.0.0")
    install_version(env, "org.example.zeta", "1.0.0")
    feed = feed_with(env, ["org.example.alpha", "org.example.zeta"])
    (env.feed_dir / "alpha-1.0.1.zip").unlink()
    service = make_service(env, feed)

    result = service.update_all()

    assert result.available == 2
    assert [item.plugin_id for item in result.updated] == [
        "org.example.zeta"
    ]
    assert [plugin_id for plugin_id, _ in result.failures] == [
        "org.example.alpha"
    ]
    assert (
        env.dest / "org.example" / "zeta" / "1.0.1"
    ).is_dir()
    assert (
        env.dest / "org.example" / "alpha" / "1.0.0"
    ).is_dir()
    assert not (
        env.dest / "org.example" / "alpha" / "1.0.1"
    ).exists()


def test_a_shipped_plugin_is_not_updated(env):
    install_version(env, "org.example.alpha", "1.0.0")
    (env.install_dir / "org.example" / "alpha").mkdir(parents=True)
    service = make_service(env, feed_with(env, ["org.example.alpha"]))

    result = service.update_all()

    assert result.available == 0
    assert result.updated == ()
