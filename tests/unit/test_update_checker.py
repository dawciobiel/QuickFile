# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Help -> Check for Updates reads the GitHub Releases API.

The check is read-only: it compares the running version with the latest
published release and gives the user the release page. A verified wheel can be
downloaded and, in a pip-managed copy, installed. All network and pip access is
injected, so these tests never reach the internet or run pip.
"""

import json
import urllib.error
from pathlib import Path

import pytest

from app.binary_update import BinaryUpdateError, StagedBinaryUpdate
from app.release_download import DownloadedPackage, ReleaseDownloadError
from app.update_checker import (
    DEFAULT_RELEASES_URL,
    STATUS_UP_TO_DATE,
    STATUS_UPDATE_AVAILABLE,
    UPDATE_CHANNEL_BETA,
    UpdateCheckError,
    UpdateCheckResult,
    check_for_updates,
    latest_release,
    result_message,
)
from app.update_installer import (
    INSTALL_FROZEN,
    INSTALL_NIX,
    INSTALL_PIP,
    InstallResult,
    UpdateInstallError,
)
from utils import update_check_dialog


class FakeResponse:
    def __init__(self, payload, encoding="utf-8"):
        if isinstance(payload, str):
            payload = payload.encode(encoding)
        self.payload = payload
        self.closed = False

    def read(self, size=-1):
        if size is None or size < 0:
            return self.payload
        return self.payload[:size]

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, response):
        self.response = response
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        return self.response


def release_payload(tag="v0.21.74", url="https://example.com/releases/v0.21.74"):
    return json.dumps(
        {
            "tag_name": tag,
            "html_url": url,
            "name": "QuickFile 0.21.74",
        }
    )


def run_check(payload, current="0.21.73"):
    opener = FakeOpener(FakeResponse(payload))
    result = check_for_updates(current, open_url=opener)
    return result, opener


def test_a_newer_release_is_reported():
    result, _ = run_check(release_payload())

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.current_version == "0.21.73"
    assert result.latest_version == "0.21.74"
    assert result.page_url == "https://example.com/releases/v0.21.74"
    assert result.tag == "v0.21.74"


def test_the_same_version_is_up_to_date():
    result, _ = run_check(release_payload(tag="v0.21.73"))

    assert result.status == STATUS_UP_TO_DATE
    assert result.latest_version == "0.21.73"


def test_an_older_release_is_up_to_date():
    result, _ = run_check(release_payload(tag="v0.20.1"))

    assert result.status == STATUS_UP_TO_DATE


def test_version_comparison_is_numeric_not_lexicographic():
    result, _ = run_check(release_payload(tag="v0.21.100"), current="0.21.99")

    assert result.status == STATUS_UPDATE_AVAILABLE


def test_a_prerelease_tag_is_normalised_to_pep_440():
    result, _ = run_check(
        release_payload(tag="v0.22.0-beta.1"), current="0.21.78"
    )

    assert result.tag == "v0.22.0-beta.1"
    assert result.latest_version == "0.22.0b1"
    assert result.status == STATUS_UPDATE_AVAILABLE


def test_a_final_release_is_newer_than_its_prerelease():
    result, _ = run_check(release_payload(tag="v0.22.0"), current="0.22.0b1")

    assert result.status == STATUS_UPDATE_AVAILABLE


def releases_payload(*releases):
    return json.dumps(
        [
            {
                "tag_name": tag,
                "html_url": url,
                "draft": draft,
            }
            for tag, url, draft in releases
        ]
    )


def run_beta_check(payload, current="0.21.78"):
    opener = FakeOpener(FakeResponse(payload))
    result = check_for_updates(
        current, channel=UPDATE_CHANNEL_BETA, open_url=opener
    )
    return result, opener


def test_the_beta_channel_uses_the_releases_list():
    _, opener = run_beta_check(
        releases_payload(("v0.22.0b1", "https://example.com/b1", False))
    )

    request = opener.requests[0]
    assert request.full_url == DEFAULT_RELEASES_URL
    assert "application/vnd.github+json" in request.get_header("Accept")


def test_the_beta_channel_picks_the_highest_release():
    result, _ = run_beta_check(
        releases_payload(
            ("v0.21.78", "https://example.com/stable", False),
            ("v0.22.0b2", "https://example.com/b2", False),
            ("v0.22.0b1", "https://example.com/b1", False),
        )
    )

    assert result.latest_version == "0.22.0b2"
    assert result.tag == "v0.22.0b2"
    assert result.page_url == "https://example.com/b2"
    assert result.status == STATUS_UPDATE_AVAILABLE


def test_the_beta_channel_prefers_a_final_release_over_its_prerelease():
    result, _ = run_beta_check(
        releases_payload(
            ("v0.22.0b2", "https://example.com/b2", False),
            ("v0.22.0", "https://example.com/final", False),
        )
    )

    assert result.latest_version == "0.22.0"


def test_the_beta_channel_skips_drafts_and_invalid_tags():
    result, _ = run_beta_check(
        releases_payload(
            ("v0.23.0", "https://example.com/draft", True),
            ("nightly", "https://example.com/nightly", False),
            ("v0.22.0b1", "https://example.com/b1", False),
        )
    )

    assert result.latest_version == "0.22.0b1"


def test_the_beta_channel_rejects_an_empty_list():
    with pytest.raises(UpdateCheckError, match="No valid release"):
        run_beta_check("[]")


def test_the_beta_channel_requires_a_list():
    with pytest.raises(UpdateCheckError, match="JSON array"):
        run_beta_check("{}")


def test_the_github_request_identifies_quickfile():
    _, opener = run_check(release_payload())

    request = opener.requests[0]
    assert request.full_url == "https://api.github.com/repos/dawciobiel/QuickFile/releases/latest"
    assert request.get_header("User-agent").startswith("QuickFile/")
    assert "application/vnd.github+json" in request.get_header("Accept")
    assert opener.timeouts == [10]


def test_an_http_error_becomes_a_readable_message():
    def opener(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 404, "Not Found", hdrs=None, fp=None
        )

    with pytest.raises(UpdateCheckError, match="Cannot check for updates"):
        check_for_updates("0.21.73", open_url=opener)


def test_a_network_error_becomes_a_readable_message():
    def opener(request, timeout=None):
        raise urllib.error.URLError("name resolution failed")

    with pytest.raises(UpdateCheckError, match="Cannot check for updates"):
        check_for_updates("0.21.73", open_url=opener)


def test_malformed_json_is_rejected():
    with pytest.raises(UpdateCheckError, match="Cannot parse"):
        run_check("{not json")


def test_a_response_that_is_not_an_object_is_rejected():
    with pytest.raises(UpdateCheckError, match="JSON object"):
        run_check("[]")


def test_a_missing_tag_name_is_rejected():
    with pytest.raises(UpdateCheckError, match="tag_name"):
        run_check(json.dumps({"html_url": "https://example.com"}))


def test_a_tag_that_is_not_a_version_is_rejected():
    with pytest.raises(UpdateCheckError, match="not a valid version"):
        run_check(release_payload(tag="release-latest"))


def test_an_oversized_response_is_rejected():
    payload = " " * (2 * 1024 * 1024)

    with pytest.raises(UpdateCheckError, match="too large"):
        run_check(payload)


def test_a_missing_release_page_falls_back_to_github():
    payload = json.dumps({"tag_name": "v0.21.74"})

    release = latest_release(open_url=FakeOpener(FakeResponse(payload)))

    assert release.page_url == "https://github.com/dawciobiel/QuickFile/releases/latest"


def test_the_update_message_points_at_the_release_page():
    result, _ = run_check(release_payload())

    title, message = result_message(result)

    assert title == "Update available"
    assert "0.21.74" in message
    assert "0.21.73" in message
    assert "https://example.com/releases/v0.21.74" in message


def test_the_current_message_names_the_running_version():
    result, _ = run_check(release_payload(tag="v0.21.73"))

    title, message = result_message(result)

    assert title == "No updates"
    assert "0.21.73" in message


def update_result():
    return UpdateCheckResult(
        status=STATUS_UPDATE_AVAILABLE,
        current_version="0.21.73",
        latest_version="0.21.75",
        page_url="https://example.com/releases/v0.21.75",
        tag="v0.21.75",
    )


def synchronous_runner(function, on_success, on_error):
    try:
        result = function()
    except Exception as error:  # noqa: BLE001 - mirrors the thread runner
        on_error(str(error))
    else:
        on_success(result)


def test_the_interactive_check_offers_the_download(monkeypatch):
    shown = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda parent, title, message, buttons: (
            shown.append((title, message))
            or update_check_dialog.QMessageBox.StandardButton.No
        ),
    )

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
    )

    assert shown
    assert shown[0][0] == "Update available"
    assert "Download the package now?" in shown[0][1]


def test_the_interactive_check_passes_the_update_channel(monkeypatch):
    seen = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda *args: None,
    )

    def checker(version, channel="stable"):
        seen.append((version, channel))
        return UpdateCheckResult(
            status=STATUS_UP_TO_DATE,
            current_version=version,
            latest_version=version,
            page_url="https://example.com",
            tag="v" + version,
        )

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.78",
        runner=synchronous_runner,
        checker=checker,
        channel=UPDATE_CHANNEL_BETA,
    )

    assert seen == [("0.21.78", UPDATE_CHANNEL_BETA)]


def test_the_interactive_check_can_download_the_package(monkeypatch, tmp_path):
    shown = []
    calls = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )

    def downloader(tag, version, destination):
        calls.append((tag, version, destination))
        return DownloadedPackage(
            path=destination,
            asset_name="QuickFile-0.21.75-py3-none-any.whl",
            size=10,
            sha256="a" * 64,
        )

    destination = str(tmp_path / "QuickFile.whl")
    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=downloader,
        kind_detector=lambda: INSTALL_NIX,
        choose_path=lambda parent, result, asset_name, file_filter: destination,
    )

    assert calls == [("v0.21.75", "0.21.75", destination)]
    assert shown
    assert shown[0][0] == "Package downloaded"
    assert destination in shown[0][1]
    assert "Install the package manually" in shown[0][1]


def frozen_update_args(tmp_path, archive_name, stager, **overrides):
    def binary_downloader(tag, version, destination):
        return DownloadedPackage(
            path=destination,
            asset_name=archive_name,
            size=10,
            sha256="a" * 64,
        )

    arguments = {
        "parent": None,
        "current_version": "0.21.73",
        "runner": synchronous_runner,
        "checker": lambda version, **kwargs: update_result(),
        "binary_downloader": binary_downloader,
        "kind_detector": lambda: INSTALL_FROZEN,
        "choose_path": lambda parent, result, asset_name, file_filter: str(
            tmp_path / asset_name
        ),
        "binary_asset": lambda version: archive_name,
        "stager": stager,
    }
    arguments.update(overrides)
    return arguments


def fake_staged_update(tmp_path, path, version):
    staging_root = tmp_path / ".quickfile-update-test"
    return StagedBinaryUpdate(
        version=version,
        archive_path=Path(path),
        install_root=tmp_path / "QuickFile",
        staging_root=staging_root,
        payload_root=staging_root / "payload" / "QuickFile",
        backup_root=staging_root / "backup",
    )


def test_a_frozen_copy_stages_the_update_and_offers_a_restart(
    monkeypatch, tmp_path
):
    shown = []
    questions = []
    calls = []
    staged_calls = []
    applied = []
    closed = []

    def question(parent, title, message, *args, **kwargs):
        questions.append((title, message))
        return update_check_dialog.QMessageBox.StandardButton.Yes

    monkeypatch.setattr(update_check_dialog.QMessageBox, "question", question)
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )

    archive_name = "QuickFile-0.21.75-linux-x86_64.tar.gz"

    def binary_downloader(tag, version, destination):
        calls.append((tag, version, destination))
        return DownloadedPackage(
            path=destination,
            asset_name=archive_name,
            size=10,
            sha256="a" * 64,
        )

    def stager(path, version):
        staged_calls.append((path, version))
        return fake_staged_update(tmp_path, path, version)

    def wheel_downloader(*args):
        raise AssertionError("a frozen copy must not download the wheel")

    seen = {}

    def choose_path(parent, result, asset_name, file_filter):
        seen["asset_name"] = asset_name
        seen["file_filter"] = file_filter
        return str(tmp_path / asset_name)

    update_check_dialog.check_for_updates_interactive(
        downloader=wheel_downloader,
        apply_update=applied.append,
        close_application=closed.append,
        **frozen_update_args(
            tmp_path,
            archive_name,
            stager,
            binary_downloader=binary_downloader,
            choose_path=choose_path,
        ),
    )

    destination = str(tmp_path / archive_name)
    assert calls == [("v0.21.75", "0.21.75", destination)]
    assert staged_calls == [(destination, "0.21.75")]
    assert seen["asset_name"] == archive_name
    assert "*.tar.gz" in seen["file_filter"]
    assert shown == []
    assert questions[-1][0] == "Update prepared"
    assert str(tmp_path / "QuickFile") in questions[-1][1]
    assert str(tmp_path / ".quickfile-update-test" / "backup") in questions[-1][1]
    assert "Restart QuickFile now" in questions[-1][1]
    assert len(applied) == 1
    assert applied[0].staging_root == tmp_path / ".quickfile-update-test"
    assert closed == [None]


def test_declining_the_restart_keeps_the_manual_instructions(
    monkeypatch, tmp_path
):
    shown = []
    applied = []
    closed = []

    def question(parent, title, message, *args, **kwargs):
        if title == "Update prepared":
            return update_check_dialog.QMessageBox.StandardButton.No
        return update_check_dialog.QMessageBox.StandardButton.Yes

    monkeypatch.setattr(update_check_dialog.QMessageBox, "question", question)
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )

    archive_name = "QuickFile-0.21.75-linux-x86_64.tar.gz"

    update_check_dialog.check_for_updates_interactive(
        apply_update=applied.append,
        close_application=closed.append,
        **frozen_update_args(
            tmp_path,
            archive_name,
            lambda path, version: fake_staged_update(tmp_path, path, version),
        ),
    )

    assert applied == []
    assert closed == []
    assert shown[0][0] == "Update prepared"
    assert str(tmp_path / ".quickfile-update-test" / "payload" / "QuickFile") in (
        shown[0][1]
    )
    assert "replace" in shown[0][1]


def test_a_failed_restart_schedule_shows_the_manual_instructions(
    monkeypatch, tmp_path
):
    shown = []
    warnings = []
    closed = []

    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args, **kwargs: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "warning",
        lambda parent, title, message: warnings.append((title, message)),
    )

    def fail(*args):
        raise BinaryUpdateError("cannot launch helper")

    archive_name = "QuickFile-0.21.75-linux-x86_64.tar.gz"

    update_check_dialog.check_for_updates_interactive(
        apply_update=fail,
        close_application=closed.append,
        **frozen_update_args(
            tmp_path,
            archive_name,
            lambda path, version: fake_staged_update(tmp_path, path, version),
        ),
    )

    assert shown == []
    assert closed == []
    assert warnings[0][0] == "Update restart failed"
    assert "cannot launch helper" in warnings[0][1]
    assert str(tmp_path / ".quickfile-update-test" / "payload" / "QuickFile") in (
        warnings[0][1]
    )


def test_a_failed_binary_staging_shows_the_manual_instructions(
    monkeypatch, tmp_path
):
    shown = []
    warnings = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "warning",
        lambda parent, title, message: warnings.append((title, message)),
    )

    archive_name = "QuickFile-0.21.75-linux-x86_64.tar.gz"

    def binary_downloader(tag, version, destination):
        return DownloadedPackage(
            path=destination,
            asset_name=archive_name,
            size=10,
            sha256="a" * 64,
        )

    def stager(path, version):
        raise BinaryUpdateError("disk full")

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        binary_downloader=binary_downloader,
        kind_detector=lambda: INSTALL_FROZEN,
        choose_path=lambda parent, result, asset_name, file_filter: str(
            tmp_path / asset_name
        ),
        binary_asset=lambda version: archive_name,
        stager=stager,
    )

    assert shown == []
    assert warnings
    assert warnings[0][0] == "Update preparation failed"
    assert "disk full" in warnings[0][1]
    assert "standalone build" in warnings[0][1]
    assert "replace the current QuickFile installation" in warnings[0][1]


def test_a_pip_copy_offers_to_install_the_downloaded_package(
    monkeypatch, tmp_path
):
    shown = []
    calls = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda parent, title, message: shown.append((title, message)),
    )

    def downloader(tag, version, destination):
        return DownloadedPackage(
            path=destination,
            asset_name="QuickFile-0.21.75-py3-none-any.whl",
            size=10,
            sha256="a" * 64,
        )

    def installer(path, version, kind):
        calls.append((path, version, kind))
        return InstallResult(version=version, output="installed")

    destination = str(tmp_path / "QuickFile.whl")
    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=downloader,
        installer=installer,
        kind_detector=lambda: INSTALL_PIP,
        choose_path=lambda parent, result, asset_name, file_filter: destination,
    )

    assert calls == [(destination, "0.21.75", INSTALL_PIP)]
    assert shown
    assert shown[0][0] == "Update installed"
    assert "0.21.75" in shown[0][1]


def test_declining_the_installation_does_nothing(monkeypatch, tmp_path):
    calls = []
    answers = iter(
        [
            update_check_dialog.QMessageBox.StandardButton.Yes,
            update_check_dialog.QMessageBox.StandardButton.No,
        ]
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox, "question", lambda *args: next(answers)
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "information",
        lambda *args: None,
    )

    def downloader(tag, version, destination):
        return DownloadedPackage(
            path=destination,
            asset_name="QuickFile-0.21.75-py3-none-any.whl",
            size=10,
            sha256="a" * 64,
        )

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=downloader,
        installer=lambda *args, **kwargs: calls.append((args, kwargs)),
        kind_detector=lambda: INSTALL_PIP,
        choose_path=lambda parent, result, asset_name, file_filter: str(tmp_path / "QuickFile.whl"),
    )

    assert calls == []


def test_a_failed_installation_is_reported(monkeypatch, tmp_path):
    shown = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "warning",
        lambda parent, title, message: shown.append((title, message)),
    )

    def downloader(tag, version, destination):
        return DownloadedPackage(
            path=destination,
            asset_name="QuickFile-0.21.75-py3-none-any.whl",
            size=10,
            sha256="a" * 64,
        )

    def installer(path, version, kind):
        raise UpdateInstallError("permission denied")

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=downloader,
        installer=installer,
        kind_detector=lambda: INSTALL_PIP,
        choose_path=lambda parent, result, asset_name, file_filter: str(tmp_path / "QuickFile.whl"),
    )

    assert shown
    assert shown[0][0] == "Installation failed"
    assert "permission denied" in shown[0][1]


def test_declining_the_download_does_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.No,
    )

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=lambda *args: calls.append(args),
        choose_path=lambda parent, result, asset_name, file_filter: "/tmp/never.whl",
    )

    assert calls == []


def test_a_failed_download_is_reported(monkeypatch):
    shown = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "question",
        lambda *args: update_check_dialog.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "warning",
        lambda parent, title, message: shown.append((title, message)),
    )

    def downloader(tag, version, destination):
        raise ReleaseDownloadError("Checksum mismatch")

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=synchronous_runner,
        checker=lambda version, **kwargs: update_result(),
        downloader=downloader,
        choose_path=lambda parent, result, asset_name, file_filter: "/tmp/package.whl",
    )

    assert shown
    assert shown[0][0] == "Download failed"
    assert "Checksum mismatch" in shown[0][1]


def test_the_interactive_check_shows_network_errors(monkeypatch):
    shown = []
    monkeypatch.setattr(
        update_check_dialog.QMessageBox,
        "warning",
        lambda parent, title, message: shown.append((title, message)),
    )

    def runner(function, on_success, on_error):
        try:
            function()
        except UpdateCheckError as error:
            on_error(str(error))

    def failing_checker(version, **kwargs):
        raise UpdateCheckError("no network")

    update_check_dialog.check_for_updates_interactive(
        parent=None,
        current_version="0.21.73",
        runner=runner,
        checker=failing_checker,
    )

    assert shown
    assert "no network" in shown[0][1]


def test_the_help_menu_offers_check_for_updates(main_window):
    window, _env = main_window

    assert "help.check_updates" in window.menu_panel.actions
