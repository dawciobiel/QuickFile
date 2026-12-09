# 7z Archiver

## Cel

Wbudowana wtyczka `org.quickfile.sevenzip_archiver` dodaje obsługę archiwów
`.7z` w obu kierunkach: tworzenie i rozpakowywanie. W przeciwieństwie do
`rar_archiver` nie wymaga zewnętrznego programu — format obsługuje biblioteka
`py7zr`.

## Zależność

`py7zr` jest zależnością hosta, nie `libs/` wtyczki:

* `flake.nix` — pakiet w interpreterze deweloperskim (Linux/Nix),
* `requirements.txt` i `pyproject.toml` — ścieżka pip dla Windows, macOS i CI,
* `scripts/package_builder/build_app.py` — `py7zr` jako ukryty import
  PyInstallera, ponieważ wtyczki są ładowane jako pliki danych i analiza
  statyczna ich nie widzi.

Dzięki temu wtyczka jest wydawana razem z aplikacją i działa bez dodatkowej
instalacji.

## Kontrakt

* `type`: `archive`
* `capabilities`: `archive.create`, `archive.extract`
* rozszerzenia: `7z`
* `sandboxed`: `true`, tak jak pozostałe wbudowane wtyczki wykonujące zadania

Ustawienia tworzenia archiwum:

| Klucz | Typ | Domyślnie | Znaczenie |
|---|---|---|---|
| `compression` | enum `lzma2` / `copy` | `lzma2` | Kompresja lub tryb składowania |
| `compresslevel` | liczba 0–9 | `5` | Poziom LZMA2; ignorowany dla `copy` |

## Zachowanie zadania

* Tworzenie liczy pliki przed zapisem, raportuje postęp i sprawdza anulowanie
  oraz pauzę przed każdym plikiem, tak jak `zip_archiver`.
* Nazwy wpisów są liczone względem katalogu nadrzędnego źródła, więc
  zaznaczenie katalogu `source` daje wpisy `source/...`.
* Rozpakowywanie waliduje każdą nazwę wpisu przed zapisem. Wpis `../`,
  ścieżka absolutna lub nazwa wychodząca poza katalog docelowy kończy zadanie
  błędem `ValueError` (ochrona przed „zip slip”).
* Każdy wpis jest rozpakowywany osobno po `reset()`, co pozwala raportować
  postęp i reagować na anulowanie również w archiwach solidnych.
* Ścieżki systemowe przechodzą przez `utils/win_paths.extended_path()`, więc
  długie ścieżki działają także na Windows; nazwy wpisów w archiwum pozostają
  zwykłymi ścieżkami relative.

## Testy

* `tests/unit/test_sevenzip_archiver_plugin.py` — tworzenie, rozpakowywanie,
  postęp, anulowanie i walidacja ścieżek.
* `tests/unit/test_bundled_archive_capabilities.py` — deklarowane capabilities.
* `tests/unit/test_bundled_task_plugins_api.py` — kontrakt `TaskPlugin`.
* `tests/unit/test_bundled_plugin_dependencies.py` — `py7zr` dostarczany przez
  środowisko hosta.
