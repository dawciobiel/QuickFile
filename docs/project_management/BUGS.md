# Bugs

## Known Issues

- **Translation**: Host `.ui` texts, bundled plugin `.ui` texts, status-bar messages,
  messages with runtime values, standard dialog captions/messages, the Properties dialog,
  plugin menu labels, plugin names and the titles, descriptions and choice labels of
  plugin settings are translated. `tests/unit/test_translations.py` enforces the lookup
  keys, the plugin `.ui` coverage, literal `setText`/`showMessage`, interpolated setter
  arguments with English words, widget-constructor arguments, the texts passed to the
  `show_error_message`/`show_info_message` helpers, plain
  `QMessageBox`/`QInputDialog`/`QFileDialog` strings, the editor window title, messages
  raised by host actions, plugin menu labels and plugin names, plugin settings texts, and
  the Plugin Management and plugin update errors. Task failure details and the task error
  dialog are translated too. Qt's own standard button labels come from
  `install_qt_translations`. The test also rejects a `translate` key built from an f-string
  (such a key never matches JSON). No known untranslated visible string remains.
- **Windows**: Compatibility issues, especially with file paths and permissions.
- **Error message**: During launching application under Garuda occur error message: 
  `/run/media/dawciobiel/4cb3e6fb-e74b-4ce8-b6db-d2f6943a2697/home/dawciobiel/PyCharmProjects/QuickFile`
  Application is located on NixOS partition:
  `Permission denied to access directory: /home/dawciobiel/PycharmProjects/QuickFile/resources/icons`

## Fixed

### Release publishing (2026-12-04)

- **The wheel was listed in `SHA256SUMS` but never uploaded**: `publish_packages`
  uploaded only the plugin packages, then generated a manifest that also
  included `--extra-asset` files. Release `v0.21.75` therefore advertised an
  application wheel that was not an asset. Extra assets are now uploaded before
  `plugin-index.json` and `SHA256SUMS`; a test asserts the full upload order.
  The broken `v0.21.75` manifest was replaced with one that lists only the
  assets that release really contains. Fixed in `0.21.76`.

### Copy (2026-12-03)

- **The copy dialog options were ignored**: `copy_operation` always replaced
  existing destination files and always copied the source metadata, so
  unchecking "Overwrite existing files" or "Preserve original modification
  date" changed nothing. The plugin now skips existing files when
  `overwrite=False`, merges a directory into an existing destination, honours
  `preserve_timestamp`, and counts skipped files as processed so progress
  still reaches 100%. Skipped bytes do not consume the speed limit.
  `copy_operation` 1.0.3; covered by `tests/unit/test_copy_options.py`.

### Move (2026-12-03)

- **The move dialog overwrite option was ignored**: `move_operation` never read
  `options["overwrite"]`, so `os.rename` replaced an existing destination file
  even when the checkbox was off. A top-level item whose destination exists is
  now skipped when `overwrite=False` (the source stays untouched); `True`
  replaces files and merges a source directory into the existing destination
  before removing it. The atomic rename now counts progress from the
  destination path, which actually exists after the rename, so same-filesystem
  moves reach 100% too. `move_operation` 1.0.2; covered by
  `tests/unit/test_move_options.py`.

### Admin relaunch (2026-12-03)

- **Closing the elevated instance left no QuickFile running**: the original
  window was closed after the acknowledgement, so the user had to start the
  application again. The original process now hides its window while the
  elevated instance runs and shows it again when `pkexec` exits, preserving
  the panels and session state. `WA_QuitOnClose` is disabled while hidden so
  the event loop survives; it is restored before the window is shown.
  Covered by `tests/unit/test_application_logic_handler.py`. Windows still
  closes the original window because `ShellExecuteW` returns no process
  handle to monitor.

### Admin relaunch (2026-12-02)

- **The elevated instance could not read the acknowledgement file**: it was
  created by root with mode `0600`, so the desktop user polling for it always
  saw "no acknowledgement". The original window then stayed open until the
  elevated instance was closed, and a misleading "did not start (exit code 0)"
  dialog with the log tail appeared afterwards. The file is now `0644`, and a
  clean exit without an acknowledgement is treated as the elevated instance
  being closed, not as a failure. The elevated instance removes the file after
  60 s because the user cannot delete a root-owned file in sticky `/tmp`.
- **The window closed even when the elevated instance never started**: the
  relaunch action closed QuickFile right after `Popen` returned, but `pkexec`
  can still be cancelled or the new process can crash before Qt starts. The
  elevated instance now writes a `--relaunch-ack` file after showing its
  window; the original instance waits for it and reports a cancelled
  authorization, a crash (with the tail of `logs/relaunch.log`) or a timeout
  instead of closing. Covered by `tests/unit/test_admin_relaunch.py` and
  `tests/unit/test_application_logic_handler.py`.

### Flat view (2026-12-02)

- **`/root` always showed a permission dialog**: `FlatFileSystemModel` had a
  hardcoded `if self._current_path == "/root"` branch that displayed
  `Permission denied to access directory: /root` even when the process was root
  and the directory was readable. Every refresh in the elevated instance —
  including a theme change — therefore popped the dialog. The branch is gone;
  only a real `OSError` from `os.listdir()` shows the error. Covered by
  `tests/unit/test_flat_view_permissions.py`; plugin `flat_view` **1.0.6**.

### Viewer (2026-12-01)

- **View modes were locked to the file extension**: `FileViewerWindow._load_file`
  disabled `Markdown` and `Code` unless the extension was recognised, so a
  Markdown file named `.md2` could not be switched from `Text` to `Markdown`,
  and `.md`/`.txt` could not be switched to `Code`. `Text`, `Markdown` and
  `Code` are now always available; the extension only chooses the initial mode.
  `Code` without a Pygments lexer shows plain text, and `Picture` stays disabled
  until a valid image is decoded. Covered by
  `tests/unit/test_standard_viewer_window.py`.

### Editor (2026-12-01)

- **An unknown extension logged a warning when the editor fell back to plain text**:
  opening or saving a file such as `file.md2` made Pygments raise `ClassNotFound`
  and `PygmentsHighlighter` logged it with `logging.warning`, even though the text
  fallback is expected. The fallback message is now logged at `debug` level.
  Covered by `test_unknown_extension_falls_back_to_text_without_a_warning` and
  `test_save_as_to_an_unknown_extension_does_not_warn`.
- **Save As from the toolbar crashed with `TypeError: expected str, bytes or
  os.PathLike object, not bool`**: `QAction.triggered` emits a `checked` bool, and
  `save_file_as` was connected directly, so the bool arrived as `file_path` and
  `os.path.abspath(False)` raised. Toolbar actions now connect through a lambda
  that drops the bool. Covered by
  `test_save_as_toolbar_action_opens_the_file_dialog`.

### Icons (2026-11-29)

- **Toolbar and menu action icons were invisible**: `utils.icon_manager.get_colorized_icon`
  built the icon with `QPixmap.loadFromData(..., "svg")`, which needs the Qt SVG
  image-format plugin. That plugin is absent from the Nix Qt build, so every action icon
  (Refresh, Go Up, Copy, the task-queue buttons and the editor/viewer toolbars) was empty
  even though the SVG files were valid. The helper now renders the recoloured SVG with
  `QSvgRenderer` at 16, 24, 32 and 48 px. Covered by `tests/unit/test_icon_manager.py`,
  which renders every bundled action icon.
- **Compare, Exit and Help had no icon**: `file.compare` and `file.exit` were missing
  from `MenuPanel`'s icon map, and the F1 Help button had no icon at all. Added the
  `join` icon for Compare, a new `exit` icon and a new `help` icon for the function-key
  bar. `MenuPanel` and `FunctionKeyPanel` now recolour their icons on `theme_changed`;
  before that they kept the black colour captured before the theme was applied.
- **Most menu actions still had no icon**: only 24 of the 34 menu actions were in
  `MenuPanel`'s icon map. Added icons for Create/Extract Archive, Calculate Checksum,
  Create Link, Modify Symbolic Link, Select by Pattern, Show Toolbar, Focus Path Edit,
  Shortcuts and About. A new test fails if any action in `MenuPanel.actions` has an
  empty icon, so future actions cannot silently ship without one.
- **Split File and Join Files had no icon**: plugin menu actions only received an icon
  when the plugin returned an `icon_path`, and `org.quickfile.file_splitter` returned
  none. `MenuPanel` now resolves an optional `icon_name` from the bundled icon set, and
  falls back to a mapping from well-known action ids (`split_file`, `join_files`). Added
  a scissors icon for Split File and a two-documents-plus icon for Join Files. Covered by
  `test_plugin_menu_actions_have_icons`.

### Editor (2026-11-16)

- **The built-in editor had no minimise/maximise buttons and blocked the app**:
  `org.quickfile.standard_editor` opened a modal `QDialog` with `exec()`, so the window
  could not be minimised or maximised and the main window waited for it. It now uses
  `EditorWindow` (`QMainWindow`, `WindowMinMaxButtonsHint`) shown non-modally, like the
  file viewer. The plugin keeps one window per absolute path in `open_editors` and raises
  the existing window when the same file is opened again. Closing with unsaved changes
  asks `Save` / `Discard` / `Cancel`; `Save` still writes and closes, and `Cancel` keeps
  the window open. `EditorWidget.has_unsaved_changes()` reads
  `QTextDocument.isModified()`, which a successful `save_file()` now clears. Closed
  windows are removed from the registry and deleted. Covered by
  `tests/unit/test_standard_editor_window.py`.

### Delete (2026-11-16)

- **"Move to Trash" was ignored on Linux**: `DeleteDialog` sends `move_to_trash=True` by
  default, but `org.quickfile.delete_operation` ignored the option and always called
  `os.remove`/`os.rmdir`; `send2trash` was only used by the Windows-only plugin. Files the
  user expected in the Trash were deleted permanently. The task now moves items with
  `send2trash` when `move_to_trash` is set. If the platform cannot create a Trash (for
  example an external partition without write access at its root), it raises
  `TrashUnavailableError` **before deleting anything**, and the error tells the user to
  uncheck "Move to Trash". The dialog also offers "Delete permanently if the Trash is
  unavailable" (`permanent_fallback`); when ticked, the plugin logs a warning and deletes
  that item permanently instead of aborting. Covered by
  `tests/unit/test_delete_operation_trash.py` and `tests/unit/test_delete_dialog_options.py`.
- **Deleting a symlink to a directory destroyed the target's contents**:
  `os.path.isdir()` follows symlinks, so the task walked the target, deleted its files and
  then failed on `os.rmdir()` of the link. Nested symlinked directories hit the same
  `rmdir` path. Deletion now treats symlinks as leaves (`os.path.islink`/`os.remove`) and
  uses `os.path.lexists` so broken links are removed too. The target is never entered.

### File browser (2026-11-16)

- **Pasting a path produced a doubled leading slash**: `Ctrl+V` did reach the path
  field (the global key filter is installed on the file view, not on the path edit,
  and `Ctrl+L` selects the whole path), but typing `/` and then pasting an absolute
  path left `//some-path`, which was then rejected as an invalid directory. The field
  now collapses a run of leading separators after every user edit, and `Enter`
  normalises repeated separators before validating the path, so `//tmp//x` navigates
  to `/tmp/x`. `..` is not resolved, so paths through symlinks keep their meaning,
  and a UNC prefix is preserved on Windows. Covered by
  `tests/unit/test_path_edit.py`.

- **"Could not get current theme data" warning on every launch**: `FlatFileSystemModel.__init__`
  calls `on_theme_changed()`, but `main.py` applies the saved theme only after `MainWindow`
  (and its file views) is built, so `ThemeManager.current_theme_data` is still empty at that
  point. The model correctly starts with empty styles and reloads them through `theme_changed`
  when the theme is applied, so the empty state is expected — it is now logged at debug level
  instead of warning. Covered by `tests/unit/test_flat_view_theme.py`.

- **Insert skipped rows when pressed quickly**: `FlatFileView.handle_key_event` toggled the
  current row and then deferred the cursor move with `QTimer.singleShot(10, ...)`. Presses
  arriving before the timer fired toggled the same row again (removing the mark) and both
  callbacks computed their target from the same, unchanged current row, so the cursor moved
  down while nothing was marked. The move is now synchronous: every keypress marks the row
  that is current at that moment and advances the cursor immediately. Covered by
  `tests/unit/test_flat_view_insert_navigation.py`.

### Task queue (2026-11-16)

- **Calculator of directory size was wired to nothing**: `ApplicationLogicHandler.calculate_directory_size`
  created a `TaskType.CALCULATE_SIZE` task without `plugin_id`, and no bundled plugin implemented
  `calculate_directory_size`, so every attempt failed with "requires a 'plugin_id'". It was first fixed
  in-process (the queue ran `FileManager.calculate_directory_size` like `SYNC`), then moved to the
  plugin it belongs to: the sandboxed `org.quickfile.directory_size`
  (`TaskPlugin` + `PluginTask`), mapped by `PLUGIN_ID_BY_ACTION["calculate_directory_size"]`.
  The plugin owns the two-pass `os.walk`, reports progress via `ctx.progress()` and cancels through
  `ctx.check_cancelled()`; replacing it only requires another plugin that declares the same action.
  Covered by `tests/unit/test_directory_size_plugin.py`, including a run over the real protocol.

- **Resuming a paused task raised `AttributeError`**: `BackgroundTaskManager.resume_task`
  read `self.active_tasks` (that mapping lives in `TaskQueueManager`) and an
  unimported `TaskStatus`, so `TaskQueueManager.resume_task` — the path behind the
  pause/resume button — crashed after a task had been paused. Pause worked because
  it only touched the task context. `resume_task` now delegates to
  `TaskContext.resume()` like `pause_task` delegates to `pause()`, which forwards
  to `SandboxedPluginWrapper.resume_task` and wakes a worker blocked in
  `wait_if_paused()`. Covered by `tests/unit/test_background_task_manager.py`,
  including the queue path and the blocked-worker wake-up.

### Plugin runtime (2026-11-15)

- **Sandboxed plugins aborted the interpreter on exit**: with plugin processes still
  running, the IPC listener thread logged and emitted Qt signals while Python was
  finalizing. Writing to an already closed stream raised
  `Fatal Python error: _enter_buffered_busy` and the process died with `SIGABRT`
  (exit 134), so the real exit code — and, in CI, the whole test report — was lost.
  A destroyed wrapper produced `RuntimeError: wrapped C/C++ object ... has been
  deleted` in the same thread. The host now logs through `_safe_log()` (skips
  `sys.is_finalizing()`, swallows closed-stream errors), emits through `_emit()`
  (tolerates a deleted QObject) and contains unexpected listener exceptions.
  The application itself was already ordering shutdown from
  `QApplication.aboutToQuit`; the fix covers exits that bypass it.
- **`pytest` collected a manual script and leaked eight plugin processes**: with
  `pytest.ini` pointing at the project root, `scripts/test_plugin_dependencies.py`
  was collected as a test. It asserts nothing and never called
  `manager.shutdown()`, so eight plugin processes and their IPC threads survived
  into the rest of the session — the trigger for the abort above. `testpaths = tests`
  now scopes plain `pytest` to the real suite, and the script shuts the manager
  down in a `finally` block so running it by hand exits cleanly too.
- **ZIP cancellation test raced the archive**: it created 1000 tiny files and slept
  50 ms before cancelling. On a fast runner the archive finished first and the test
  failed with "Task finished successfully instead of being cancelled" while the
  runtime was correct. It now builds 32 MB of incompressible data and cancels only
  after the plugin reports progress, so the task is provably still writing.

### File operations (2026-11-15)

- **Copy/move/delete failed with "Plugin not found"**: the dialogs stored the plugin *type*
  (`org.quickfile.standard_operations`) in `options["plugin_id"]`, but a task needs the plugin
  *id* (`org.quickfile.copy_operation`, `...move_operation`, `...delete_operation`). The queue
  now falls back to the bundled plugin that implements the task's action and logs a warning,
  and the dialogs use the new `app/plugin_ids.py` constants instead of string literals.

### Build, environment and plugins (2026-11-14)

- **Plugin loading ran `pip install`**: `PluginDependencyManager` installed declared
  dependencies into the plugin's `libs/` directory during startup. That required network
  access, changed the runtime environment silently and made tests hang. Loading now only
  checks dependencies; installation is an explicit action.
- **Plugin attribute lookup froze the caller for 10s**: `SandboxedPluginWrapper.__getattr__`
  answered every name with a synchronous RPC. The plugin process now reports its public
  methods in a `READY` message and unknown names raise `AttributeError` immediately.
- **Wheel was unusable**: it shipped no `.ui` files, icons, themes, translations or plugin
  modules. Runtime data now lives in the `resources` package and is declared as
  package-data; plugins are shipped as data because their directories are not importable
  packages.
- **Environment was unreproducible**: Nix, direnv, a virtualenv and pip were mixed, and
  `requirements.txt` pinned the project to an old commit. The flake is now the single
  source of truth on Linux; pip files remain as a documented secondary path.

### Viewer (`standard_viewer`)

- **Focus Issues**: Fixed a bug where the viewer window would not get focus upon opening.
- **Rendering Artifacts**: Fixed horizontal lines appearing in the code view by synchronizing widget background with the Pygments style.
- **Missing Toolbar Buttons**: Fixed an issue where some view mode buttons (HEX, DEC) were not visible on the toolbar.
- **Incorrect Dialog Parenting**: Fixed a bug where opening the "Properties" dialog from the viewer would cause the main window to
  incorrectly come to the foreground.
- **Incorrect Default Mode**: Fixed an issue where `.txt` files were incorrectly opened in "Code" mode instead of "Text" mode.

### General

`run/media/dawciobiel/Nixos-root/@/home/dawciobiel/PyCharmProjects/QuickFile/`
- **Plugin Initialization Order**: Fixed a bug where UI extension plugins were initialized before the main UI was fully built, preventing them from adding elements to the menu.
- **Plugin Internal Imports**: Fixed a `ModuleNotFoundError` for plugins with internal dependencies by modifying `sys.path` during the loading process in `PluginManager`.
- **`TypeError` in `findChildren`**: Fixed a `TypeError` in the feedback plugin caused by passing a string (`"QMenu"`) instead of a type (`QMenu`) to `findChildren`.
- **Disabled Widget Styling**: Fixed an issue where disabled widgets were not visually "grayed out" by adding styles for the `:disabled` state to the application's QSS files.
- **Plugin Loading Error**: Fixed `KeyError: 'id'` during plugin loading by adding missing 'id' fields to all `metadata.json` files.
- **Blank Window on Startup**: Fixed an issue where the application would start with an empty window if panel settings were corrupted or empty. Added a fallback to default tabs.
- **Hanging selection with Insert**: Fixed an issue where files selected with the Insert key were not cleared after an operation, causing errors on subsequent actions.
- **Queue Panel Issues**:
  - Fixed tasks disappearing from the queue panel.
  - Fixed progress bars not updating.
  - Fixed column resizing being disabled.
- **No column resize in Queue**: Fixed by setting the resize mode to Interactive.
- **Space in external command**: Fixed an issue where external commands (F3/F4) would fail if the filename contained spaces and the command template was not quoted.
- **`AttributeError` on startup**: Multiple `AttributeError` issues related to `MenuPanel` and `UIManager` have been fixed.
- **`TypeError` in 'Change Owner' dialog**: Fixed by setting layout stretch programmatically.
- **`metaclass conflict`**: Resolved by creating a custom metaclass for `AbstractFileSystemModel`.
- **`ImportError` for `FileStyleRole`**: Fixed by moving the definition to `styling_delegate.py`.
- **`NameError` for `TaskType`**: Added missing import in `folder_browser.py`.
- **Broken shortcuts for Favorites**: Corrected action IDs in `ShortcutsManager`.
- **UI Freeze**: Long-running operations (copy, move, delete) can freeze the UI.
