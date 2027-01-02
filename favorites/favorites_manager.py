import os
import json
import shutil


class FavoritesManager:
    MAX_RECENT_PATHS = 20

    def __init__(self):
        config_dir = os.path.join(os.path.expanduser("~"), ".config", "QuickFile")
        os.makedirs(config_dir, exist_ok=True)
        self.favorites_file = os.path.join(config_dir, "favorites.json")
        self.recent_paths_file = os.path.join(config_dir, "recent_paths.json")

        # Migrate old bookmarks file if it exists
        old_bookmarks_file = os.path.join(os.path.expanduser("~"), ".quickfile_bookmarks.json")
        if os.path.exists(old_bookmarks_file) and not os.path.exists(self.favorites_file):
            shutil.move(old_bookmarks_file, self.favorites_file)
        
        # Also check for old bookmarks.json
        old_bookmarks_json = os.path.join(config_dir, "bookmarks.json")
        if os.path.exists(old_bookmarks_json) and not os.path.exists(self.favorites_file):
            shutil.move(old_bookmarks_json, self.favorites_file)

        self.favorites = self.load_favorites()
        self.recent_paths = self.load_recent_paths()

    def load_favorites(self):
        if os.path.exists(self.favorites_file):
            try:
                with open(self.favorites_file, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return []
        return []

    def save_favorites(self):
        with open(self.favorites_file, 'w') as f:
            json.dump(self.favorites, f, indent=4)

    def add_favorite(self, path):
        if path not in self.favorites:
            self.favorites.append(path)
            self.save_favorites()

    def remove_favorite(self, path):
        if path in self.favorites:
            self.favorites.remove(path)
            self.save_favorites()

    def get_favorites(self):
        return self.favorites

    def load_recent_paths(self):
        if not os.path.exists(self.recent_paths_file):
            return []
        try:
            with open(self.recent_paths_file, 'r') as f:
                loaded = json.load(f)
        except (json.JSONDecodeError, IOError):
            return []
        if not isinstance(loaded, list):
            return []
        recent_paths = []
        for path in loaded:
            if not isinstance(path, str) or not path or path in recent_paths:
                continue
            recent_paths.append(path)
            if len(recent_paths) >= self.MAX_RECENT_PATHS:
                break
        return recent_paths

    def save_recent_paths(self):
        directory = os.path.dirname(self.recent_paths_file)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.recent_paths_file, 'w') as f:
            json.dump(self.recent_paths, f, indent=4)

    def add_recent_path(self, path):
        if not isinstance(path, str) or not path:
            return
        if path in self.recent_paths:
            self.recent_paths.remove(path)
        self.recent_paths.insert(0, path)
        del self.recent_paths[self.MAX_RECENT_PATHS:]
        self.save_recent_paths()

    def remove_recent_path(self, path):
        if path in self.recent_paths:
            self.recent_paths.remove(path)
            self.save_recent_paths()

    def clear_recent_paths(self):
        if not self.recent_paths:
            return
        self.recent_paths = []
        self.save_recent_paths()

    def get_recent_paths(self):
        return list(self.recent_paths)
