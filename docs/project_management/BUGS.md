# Bugs

Current known issues, notes and recent fixes. Older fixed bugs are in
[`BUGS-archive.md`](BUGS-archive.md).

## Known Issues

None.

## Notes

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

## Recent fixes

### Remote file opening (2026-12-21)

- **Large remote files blocked the window while downloading**: opening a file
  in the remote viewer or editor downloaded it synchronously on the GUI thread
  without a progress dialog or a way to cancel. `RemoteDocumentManager` now
  downloads in a `QThreadPool` worker behind `RemoteDownloadDialog`, which
  shows determinate progress (or an indeterminate bar when the size is
  unknown) and a `Cancel` button. Cancelling stops the provider at its next
  checkpoint, removes the temporary copy and leaves the viewer/editor closed;
  the preview or editor opens on the GUI thread only after the download
  succeeds. Covered by `tests/unit/test_remote_documents.py` and
  `tests/unit/test_remote_download_dialog.py`.

### UI responsiveness (2026-12-20)

- **The old "UI freezes during long operations" report is stale**: verified on
  `0.21.123` with the real sandboxed plugins and the Qt event loop. During a
  throttled copy the event-loop timer keeps firing, and Cancel marks the task
  `CANCELLED` in under 1.5 s; the cross-device move fallback behaves the same.
  Delete checks cancellation between entries and is covered by a deterministic
  unit test, and the remaining skipped move/delete cancellation tests were
  replaced by active ones. Coverage: `tests/e2e/test_ui_responsiveness.py`,
  `tests/unit/test_move_options.py` and `tests/unit/test_delete_operation_trash.py`.

### Flat view path errors (2026-12-20)

- **An unreadable saved folder still opened a startup dialog**: `FlatFileSystemModel` caught `OSError` from `os.listdir()` and showed a blocking `Permission Error` message. It now records the failed path in `last_error`; `FlatFileView` emits the new `path_error` signal after `path_changed`, and `PanelWidget` switches to its inline error state (red path field, disabled listing) without opening a dialog. This covers both missing saved tabs and existing directories the process cannot read, including the Garuda/NixOS report. Plugin `flat_view` **1.0.7**; covered by `tests/unit/test_flat_view_permissions.py` and `tests/unit/test_path_edit.py`.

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
