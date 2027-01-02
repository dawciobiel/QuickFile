# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import pytest
import json
from favorites.favorites_manager import FavoritesManager

@pytest.fixture
def mock_favorites_file(tmp_path):
    """Fixture to create a temporary favorites file path."""
    return tmp_path / "favorites.json"

@pytest.fixture
def favorites_manager(mocker, mock_favorites_file):
    """Fixture to create a FavoritesManager instance with a mocked favorites file."""
    # Mock migration logic to prevent side effects
    mocker.patch('favorites.favorites_manager.os.path.exists', return_value=False)
    
    # Let the manager initialize normally (it will point to a real config path)
    fm = FavoritesManager()
    
    # NOW, patch the instance's file path to our temporary one
    fm.favorites_file = str(mock_favorites_file)
    fm.recent_paths_file = str(mock_favorites_file.parent / "recent_paths.json")
    # Reset lists as they might have loaded from a real file
    fm.favorites = []
    fm.recent_paths = []

    return fm

def test_initialization_with_no_file(favorites_manager):
    """Test that favorites list is empty when no file exists."""
    assert favorites_manager.get_favorites() == []

def test_add_favorite(favorites_manager):
    """Test adding a new favorite path."""
    path = "/home/user/documents"
    favorites_manager.add_favorite(path)
    assert favorites_manager.get_favorites() == [path]

def test_add_duplicate_favorite(favorites_manager):
    """Test that adding a duplicate favorite does not change the list."""
    path = "/home/user/pictures"
    favorites_manager.add_favorite(path)
    favorites_manager.add_favorite(path) # Add again
    assert favorites_manager.get_favorites() == [path]

def test_remove_favorite(favorites_manager):
    """Test removing an existing favorite."""
    path1 = "/home/user/music"
    path2 = "/home/user/videos"
    favorites_manager.add_favorite(path1)
    favorites_manager.add_favorite(path2)
    
    favorites_manager.remove_favorite(path1)
    
    assert favorites_manager.get_favorites() == [path2]

def test_remove_non_existent_favorite(favorites_manager):
    """Test that removing a non-existent favorite does nothing."""
    path = "/home/user/downloads"
    favorites_manager.add_favorite(path)
    
    favorites_manager.remove_favorite("/non/existent/path")
    
    assert favorites_manager.get_favorites() == [path]

def test_favorites_are_saved_to_file(favorites_manager, mock_favorites_file):
    """Test that changes are correctly saved to the file."""
    path = "/home/user/desktop"
    favorites_manager.add_favorite(path)
    
    with open(mock_favorites_file, 'r') as f:
        saved_favorites = json.load(f)
    
    assert saved_favorites == [path]
    
    favorites_manager.remove_favorite(path)
    
    with open(mock_favorites_file, 'r') as f:
        saved_favorites_after_remove = json.load(f)
        
    assert saved_favorites_after_remove == []

def test_remote_favorite_is_saved_and_loaded(
    mocker, favorites_manager, mock_favorites_file
):
    """Remote URLs are stored as plain strings without local path checks."""
    remote = "ftp://Work/pub"
    favorites_manager.add_favorite(remote)
    favorites_manager.add_favorite(remote)

    with open(mock_favorites_file, "r") as f:
        assert json.load(f) == [remote]

    mocker.patch(
        "favorites.favorites_manager.os.path.exists",
        side_effect=lambda path: str(path) == str(mock_favorites_file),
    )

    assert favorites_manager.load_favorites() == [remote]


def test_loading_from_existing_file(mocker, mock_favorites_file):
    """Test that favorites are correctly loaded from an existing file."""
    initial_favorites = ["/path/one", "/path/two"]
    with open(mock_favorites_file, 'w') as f:
        json.dump(initial_favorites, f)

    # We need to patch exists to return True for this specific test
    def exists_side_effect(path):
        return str(path) == str(mock_favorites_file)

    mocker.patch('favorites.favorites_manager.os.path.exists', side_effect=exists_side_effect)
    
    # Let the manager initialize normally
    fm = FavoritesManager()
    # And then patch its file path
    fm.favorites_file = str(mock_favorites_file)
    # Manually call load_favorites again to load from our mock file
    fm.favorites = fm.load_favorites()
    
    assert fm.get_favorites() == initial_favorites


def test_recent_paths_are_deduplicated_and_newest_first(favorites_manager):
    manager = favorites_manager
    manager.add_recent_path("ftp://Work/a")
    manager.add_recent_path("ftp://Work/b")
    manager.add_recent_path("ftp://Work/a")

    assert manager.get_recent_paths() == [
        "ftp://Work/a",
        "ftp://Work/b",
    ]


def test_recent_paths_are_limited(favorites_manager):
    manager = favorites_manager
    limit = FavoritesManager.MAX_RECENT_PATHS
    for index in range(limit + 3):
        manager.add_recent_path(f"ftp://Work/{index}")

    recent = manager.get_recent_paths()
    assert len(recent) == limit
    assert recent[0] == f"ftp://Work/{limit + 2}"


def test_recent_paths_are_saved_loaded_and_removed(favorites_manager, mocker):
    manager = favorites_manager
    manager.add_recent_path("ftp://Work/a")
    manager.add_recent_path("sftp://Home/b")

    with open(manager.recent_paths_file, "r") as handle:
        assert json.load(handle) == [
            "sftp://Home/b",
            "ftp://Work/a",
        ]

    mocker.patch(
        "favorites.favorites_manager.os.path.exists",
        side_effect=lambda path: str(path) == manager.recent_paths_file,
    )
    reopened = FavoritesManager()
    reopened.recent_paths_file = manager.recent_paths_file
    reopened.recent_paths = reopened.load_recent_paths()
    assert reopened.get_recent_paths() == [
        "sftp://Home/b",
        "ftp://Work/a",
    ]

    reopened.remove_recent_path("sftp://Home/b")
    assert reopened.get_recent_paths() == ["ftp://Work/a"]

    reopened.clear_recent_paths()
    assert reopened.get_recent_paths() == []
    with open(manager.recent_paths_file, "r") as handle:
        assert json.load(handle) == []


def test_invalid_recent_paths_file_is_ignored(favorites_manager):
    manager = favorites_manager
    with open(manager.recent_paths_file, "w") as handle:
        handle.write("not json")

    assert manager.load_recent_paths() == []
