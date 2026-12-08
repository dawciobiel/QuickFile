# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import logging
import os
import shutil

from app.task_queue_manager import TaskStatus
from app.translation_manager import translation_manager
from utils.win_paths import (
    CONTROL_CHARACTER,
    INVALID_CHARACTER,
    RESERVED,
    TOO_LONG,
    TRAILING_DOT_OR_SPACE,
    InvalidWindowsName,
    display_path,
    extended_path,
    validate_component,
)


class FileManagerError(Exception):
    pass

class FileManager:
    def __init__(self):
        pass

    def _validate_path(self, path, must_exist=True, is_directory=False, is_file=False, name="Path"):
        name = translation_manager.translate("FileManager", name)
        if not path:
            raise ValueError(
                translation_manager.translate("FileManager", "{name} cannot be empty.")
                .format(name=name)
            )
        native_path = extended_path(path)
        if must_exist and not os.path.exists(native_path):
            raise FileNotFoundError(
                translation_manager.translate("FileManager", "{name} '{path}' does not exist.")
                .format(name=name, path=display_path(path))
            )
        if os.path.exists(native_path):
            if is_directory and not os.path.isdir(native_path):
                raise NotADirectoryError(
                    translation_manager.translate("FileManager", "{name} '{path}' is not a directory.")
                    .format(name=name, path=display_path(path))
                )
            if is_file and not os.path.isfile(native_path):
                raise IsADirectoryError(
                    translation_manager.translate("FileManager", "{name} '{path}' is not a file.")
                    .format(name=name, path=display_path(path))
                )
        return native_path

    def _validate_name(self, name):
        """Reject names Windows cannot store; other systems keep their rules."""
        try:
            validate_component(name)
        except InvalidWindowsName as error:
            raise ValueError(self._name_error_message(name, error.reason)) from error

    def _name_error_message(self, name, reason):
        messages = {
            RESERVED: "The name '{name}' is reserved on Windows.",
            INVALID_CHARACTER: (
                "The name '{name}' contains characters that Windows does not allow."
            ),
            CONTROL_CHARACTER: "The name '{name}' contains control characters.",
            TRAILING_DOT_OR_SPACE: (
                "The name '{name}' cannot end with a space or a period on Windows."
            ),
            TOO_LONG: (
                "The name '{name}' is too long; Windows allows at most 255 characters."
            ),
        }
        template = messages.get(
            reason, "The name '{name}' is not valid on Windows."
        )
        return translation_manager.translate("FileManager", template).format(
            name=name
        )

    def _get_total_size(self, paths):
        total_size = 0
        for path in paths:
            native_path = extended_path(path)
            if os.path.isdir(native_path):
                for dirpath, dirnames, filenames in os.walk(native_path):
                    for f in filenames:
                        fp = os.path.join(dirpath, f)
                        if not os.path.islink(fp):
                            try:
                                total_size += os.path.getsize(fp)
                            except OSError:
                                pass
            else:
                if not os.path.islink(native_path):
                    try:
                        total_size += os.path.getsize(native_path)
                    except OSError:
                        pass
        return total_size

    def copy_items_with_options(self, source_paths, destination_path, options, task):
        total_size = self._get_total_size(source_paths)
        copied_size = 0
        native_destination = extended_path(destination_path)

        for src_path in source_paths:
            if task.status == TaskStatus.CANCELLED:
                break

            native_source = extended_path(src_path)
            base_name = os.path.basename(native_source)
            dest_full_path = os.path.join(native_destination, base_name)

            if os.path.exists(dest_full_path) and not options.get("overwrite"):
                continue

            if os.path.isdir(native_source):
                # We need to manually walk and copy to update overall progress
                for dirpath, dirnames, filenames in os.walk(native_source):
                    if task.status == TaskStatus.CANCELLED:
                        break

                    # Create corresponding directories in destination
                    relative_dir = os.path.relpath(dirpath, native_source)
                    dest_dir = os.path.join(dest_full_path, relative_dir)
                    os.makedirs(dest_dir, exist_ok=True)

                    for filename in filenames:
                        if task.status == TaskStatus.CANCELLED:
                            break

                        src_file = os.path.join(dirpath, filename)
                        dest_file = os.path.join(dest_dir, filename)

                        copied_size = self._copy_file_with_progress(src_file, dest_file, task, total_size, copied_size)
            else:
                copied_size = self._copy_file_with_progress(native_source, dest_full_path, task, total_size, copied_size)

    def _copy_file_with_progress(self, src, dst, task, total_size, copied_size):
        native_src = extended_path(src)
        native_dst = extended_path(dst)
        try:
            file_size = os.path.getsize(native_src)
        except OSError:
            return copied_size # Skip if file size can't be determined

        task.set_details(f"Copying: {os.path.basename(native_src)}")

        with open(native_src, 'rb') as fsrc, open(native_dst, 'wb') as fdst:
            copied = 0
            while True:
                if task.status == TaskStatus.CANCELLED:
                    break
                buf = fsrc.read(16 * 1024)
                if not buf:
                    break
                fdst.write(buf)
                copied += len(buf)

                if file_size > 0:
                    task.set_progress(int(copied * 100 / file_size))

                if total_size > 0:
                    overall_copied = copied_size + copied
                    task.set_overall_progress(int(overall_copied * 100 / total_size))

        shutil.copymode(native_src, native_dst)
        return copied_size + file_size

    def rename_item(self, old_path, new_name):
        try:
            native_old_path = self._validate_path(old_path, must_exist=True, name="Old path")
            if not new_name:
                raise ValueError(translation_manager.translate("FileManager", "New name cannot be empty."))
            self._validate_name(new_name)

            directory = os.path.dirname(native_old_path)
            new_path = os.path.join(directory, new_name)
            if os.path.exists(new_path):
                raise FileExistsError(
                    translation_manager.translate(
                        "FileManager", "An item named '{name}' already exists in '{directory}'."
                    ).format(name=new_name, directory=display_path(directory))
                )
            os.rename(native_old_path, new_path)
            return translation_manager.translate("FileManager", "Renamed to: {name}").format(
                name=new_name
            )
        except (ValueError, FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError) as e:
            raise e
        except OSError as e:
            logging.exception(f"Error renaming item {old_path} to {new_name}: {e}")
            raise FileManagerError(
                translation_manager.translate("FileManager", "Error renaming item: {error}")
                .format(error=e)
            )

    def create_file(self, directory, file_name):
        file_path = None
        try:
            native_directory = self._validate_path(directory, must_exist=True, name="Directory")
            if not file_name:
                raise ValueError(translation_manager.translate("FileManager", "File name cannot be empty."))
            self._validate_name(file_name)

            file_path = os.path.join(native_directory, file_name)
            if os.path.exists(file_path):
                raise FileExistsError(
                    translation_manager.translate(
                        "FileManager", "File '{name}' already exists."
                    ).format(name=file_name)
                )

            with open(file_path, 'w') as f:
                pass
            return translation_manager.translate("FileManager", "File created: {path}").format(
                path=display_path(file_path)
            )
        except (ValueError, FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError) as e:
            raise e
        except OSError as e:
            path_info = display_path(file_path) if file_path else "unknown path"
            logging.exception(f"Error creating file {path_info}: {e}")
            raise FileManagerError(
                translation_manager.translate("FileManager", "Error creating file: {error}")
                .format(error=e)
            )

    def create_directory(self, parent_directory, directory_name):
        directory_path = None
        try:
            native_parent = self._validate_path(parent_directory, must_exist=True, name="Parent directory")
            if not directory_name:
                raise ValueError(translation_manager.translate("FileManager", "Folder name cannot be empty."))
            self._validate_name(directory_name)

            directory_path = os.path.join(native_parent, directory_name)
            if os.path.exists(directory_path):
                raise FileExistsError(
                    translation_manager.translate(
                        "FileManager", "Folder '{name}' already exists."
                    ).format(name=directory_name)
                )

            os.makedirs(directory_path)
            return translation_manager.translate("FileManager", "Folder created: {path}").format(
                path=display_path(directory_path)
            )
        except (ValueError, FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError) as e:
            raise e
        except OSError as e:
            path_info = display_path(directory_path) if directory_path else "unknown path"
            logging.exception(f"Error creating directory {path_info}: {e}")
            raise FileManagerError(
                translation_manager.translate("FileManager", "Error creating directory: {error}")
                .format(error=e)
            )
