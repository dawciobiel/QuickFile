# Building QuickFile from Source

This document provides instructions on how to build a standalone executable version of QuickFile from the source code using `PyInstaller`.

## Prerequisites

1.  **Python**: A compatible version of Python (e.g., 3.11+) must be installed.
2.  **Virtual Environment**: It is highly recommended to use a virtual environment to manage dependencies.
3.  **Dependencies**: All required development dependencies must be installed.

## Setup

1.  **Clone the repository**:
    ```sh
    git clone https://github.com/dawciobiel/QuickFile.git
    cd QuickFile
    ```

2.  **Create and activate a virtual environment**:
    *   On Linux/macOS:
        ```sh
        python3 -m venv .venv
        source .venv/bin/activate
        ```
    *   On Windows:
        ```sh
        python -m venv .venv
        .venv\Scripts\activate
        ```

3.  **Install dependencies**:
    Install all necessary packages, including `PyInstaller`, using the development requirements file.
    ```sh
    pip install -r requirements-dev.txt
    ```

## Building the Application

The project includes a dedicated build script that handles the `PyInstaller` configuration.

1.  **Run the build script**:
    From the root of the project directory, execute the following command:
    ```sh
    python scripts/package_builder/build_app.py
    ```

2.  **Locate the output**:
    The script will create two directories:
    *   `build/`: Contains temporary files used by `PyInstaller`. This can be safely deleted after the build.
    *   `dist/`: Contains the final application bundle.

3.  **Run the application**:
    Navigate to the distribution directory. The executable application will be inside a folder named `QuickFile`.
    *   On Linux/macOS:
        ```sh
        cd dist/QuickFile
        ./QuickFile
        ```
    *   On Windows:
        ```sh
        cd dist\QuickFile
        QuickFile.exe
        ```

## Build Script Details

The `scripts/package_builder/build_app.py` script automates the process by passing the correct arguments to `PyInstaller`. This includes:
*   Specifying the main entry point (`main.py`).
*   Bundling all necessary data files (UI files, icons, themes, translations, configs, and bundled plugins) using the `--add-data` flag.
*   Including hidden imports that `PyInstaller` might miss due to dynamic loading (e.g., in `PluginManager`).
*   Setting the application name and output directories.
*   Including hidden imports used only by bundled plugins and Qt modules
    loaded dynamically (for example `PyQt6.QtMultimedia`).

Useful options:

```sh
# Single executable instead of a directory
python scripts/package_builder/build_app.py --onefile

# Keep a console for debugging
python scripts/package_builder/build_app.py --console

# Print the PyInstaller command without running it
python scripts/package_builder/build_app.py --dry-run

# Choose output directories
python scripts/package_builder/build_app.py --dist dist --work build
```

If the build process fails, check the output for any `ModuleNotFoundError` or `FileNotFoundError` messages, as they may indicate that a new dependency or data file needs to be added to the build script.

## Release Archive

The release workflow wraps every platform build in a deterministic archive:

| Platform | Source | Asset |
| --- | --- | --- |
| Linux | `dist/QuickFile` | `QuickFile-<version>-linux-<machine>.tar.gz` |
| Windows | `dist\QuickFile` | `QuickFile-<version>-windows-<machine>.zip` |
| macOS | `dist/QuickFile.app` | `QuickFile-<version>-macos-<machine>.tar.gz` |

```sh
python scripts/package_builder/archive_binary.py \
  --source dist/QuickFile \
  --output dist/release \
  --version 0.21.91

# macOS app bundle
python scripts/package_builder/archive_binary.py \
  --source dist/QuickFile.app \
  --output dist/release \
  --version 0.21.91
```

Unpacking a Linux or Windows archive creates a `QuickFile/` directory with the
executable and all bundled data. The macOS archive contains the complete
`QuickFile.app` bundle. Archives are deterministic and keep the executable bit.

The release workflow builds all three platforms, signs them when certificates
are configured, starts each binary with
`scripts/package_builder/smoke_binary.py` and only then publishes the archives
next to the wheel. Without the signing secrets the macOS build is not signed or
notarized, so Gatekeeper may ask for confirmation on first launch; Windows
binaries are then unsigned as well. How to configure the optional certificates
is described in `docs/architecture/code-signing.md`.

```sh
python scripts/package_builder/smoke_binary.py \
  --executable dist/QuickFile/QuickFile --timeout 25
```
