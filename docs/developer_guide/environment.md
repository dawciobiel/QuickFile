# Środowisko developerskie

## Zasada: jedno źródło prawdy

Środowisko definiuje **wyłącznie `flake.nix`**. Nie używamy `python -m venv`, `pip install`
ani `pip freeze` w katalogu projektu. Mieszanie Nix-a, pip-a i ręcznego virtualenv było
przyczyną sytuacji, w której aplikacja „raz działała, raz nie”, zależnie od tego, która
sesja terminala była aktywna.

`requirements.txt` istnieje jako **ścieżka drugorzędna** dla systemów bez Nix
(Windows, macOS, CI). Na Linuksie z Nix nie jest używany.

## Szybki start

```bash
direnv allow        # po każdej zmianie .envrc
```

Weryfikacja, że jesteś w poprawnym środowisku:

```bash
which python        # musi wskazywać /nix/store/...-python3.12...-env/bin/python
python -V           # Python 3.12.x
python -c "import PyQt6.QtCore as c; print(c.PYQT_VERSION_STR)"   # 6.8.0
```

Jeśli `which python` wskazuje `/usr/bin/python`, `.envrc` nie jest załadowany —
uruchom `direnv allow` albo wejdź w katalog projektu ponownie.

Bez direnv:

```bash
nix develop
```

## Uruchomienie aplikacji

```bash
python main.py
```

## Testy

```bash
python -m pytest tests/unit -q
python -m pytest tests/e2e -q
```

Testy nie wymagają przygotowywania `HOME` ani kopiowania pluginów: `PluginManager`
sam instaluje wbudowane wtyczki w `~/.config/QuickFile/plugins`. Do izolacji wystarczy
podstawić dowolny katalog:

```bash
HOME=/tmp/quickfile-test QT_QPA_PLATFORM=offscreen python -m pytest tests/e2e -q
```

`QT_QPA_PLATFORM=offscreen` jest wymagane na maszynie bez wyświetlacza.

Wtyczki spoza wydania (te, które wymagają programu w systemie albo nie mogą być
redystrybuowane) leżą w `~/.config/QuickFile/plugins-external/`. Ten katalog jest tylko
skanowany: aplikacja nic do niego nie instaluje i nie odświeża. Kolizja `id` z wtyczką
z wydania jest logowana jako błąd, a kopia zewnętrzna jest pomijana.

Ich źródła leżą w repozytorium w `plugins-external/<grupa>/<artefakt>/<wersja>/`. Ten katalog
nie jest częścią wydania: `PluginManager` czyta wyłącznie `plugins/`, a `plugins-external/`
służy do budowania paczek.

Instalacja wtyczki zewnętrznej to jawna akcja offline:

```bash
python -m app.plugin_installer install <paczka.zip|katalog>
```

## Dodawanie zależności

1. Dopisz pakiet do listy `python312.withPackages` w `flake.nix`.
2. `direnv reload` (albo ponowne wejście w katalog).
3. Jeśli zależność ma działać także na ścieżce pip — dopisz ją do `requirements.txt`
   i `dependencies` w `pyproject.toml`, w wersji zgodnej z nixpkgs.

Nie instaluj niczego przez `pip` w devShellu: zmiana zniknie przy następnym wejściu
w katalog i rozjedzie się z definicją środowiska.

## Pakowanie

```bash
python -m build --wheel
unzip -l dist/*.whl | less
```

Wheel zawiera kod aplikacji, zasoby (`resources/`), pliki `.ui` oraz wtyczki wbudowane
(jako dane — katalogi wtyczek nie są importowalnymi pakietami). Po instalacji
`QuickFile` jest dostępny jako komenda GUI i przy pierwszym starcie instaluje wbudowane
wtyczki w `~/.config/QuickFile/plugins`.

Dystrybucja desktopowa odbywa się przez PyInstaller:

```bash
python scripts/package_builder/build_app.py            # katalog dist/QuickFile
python scripts/package_builder/build_app.py --onefile  # pojedynczy plik
python scripts/package_builder/build_app.py --dry-run  # tylko wydruk komendy
```

Skrypt dołącza `ui/`, `resources/` i `plugins/` jako dane oraz ukryte importy
wymagane przez dynamicznie ładowane wtyczki (m.in. `utils.encoding`,
`utils.icon_manager`, `PyQt6.QtMultimedia`). Dzięki temu binarium ma motywy,
tłumaczenia, ikony, dźwięki i wbudowane wtyczki bez katalogu źródeł.

Workflow wydania podpisuje binaria Windows i macOS, gdy w repozytorium są
skonfigurowane odpowiednie sekrety; bez nich buildy pozostają niepodpisane.
Instrukcję generowania certyfikatów, dodawania sekretów i weryfikacji opisuje
`docs/architecture/code-signing.md`.

Archiwum wydania tworzy `scripts/package_builder/archive_binary.py`:

```bash
python scripts/package_builder/archive_binary.py \
  --source dist/QuickFile --output dist/release
```

Linux i macOS dostają deterministyczne `.tar.gz` (Linux: katalog `QuickFile/`,
macOS: pełny `QuickFile.app`), a Windows `.zip` z katalogiem `QuickFile/`.
Archiwum zachowuje bit wykonywalny. Workflow wydania buduje wszystkie trzy
platformy, uruchamia każdy binarny plik przez
`scripts/package_builder/smoke_binary.py` i publikuje archiwa obok koła
aplikacji. Gdy sekrety podpisywania nie są skonfigurowane, build macOS nie jest
podpisywany ani notaryzowany i Gatekeeper może poprosić o potwierdzenie przy
pierwszym uruchomieniu.

Paczki pojedynczych wtyczek (format przyjmowany przez instalator) buduje:

```bash
python scripts/build_plugin_package.py --all            # dist/plugins/*.zip
python scripts/build_plugin_package.py plugins/org.quickfile/zip_archiver
python scripts/build_plugin_package.py --all --source-root plugins-external --output dist/plugins-external
```

Budowanie jest deterministyczne i kończy się instalacją własnego wyniku w katalogu
tymczasowym — paczka, której nie da się zainstalować, nie powstaje. Wtyczki zewnętrzne mają
źródła w `plugins-external/`, więc buduje się je drugim wywołaniem z `--source-root`.

Paczki motywów buduje:

```bash
python scripts/build_theme_package.py --all
python scripts/build_theme_package.py resources/themes/dark
```

Instalacja paczki motywu: `python -m app.theme_installer dist/themes/nord-1.0.0.zip`.
Motywy użytkownika trafiają do `~/.config/QuickFile/themes/<id>` i zastępują
wbudowane o tym samym `id`.

Paczki tłumaczeń buduje:

```bash
python scripts/build_translation_package.py --all
python scripts/build_translation_package.py pl_PL
```

Wersje języków są niezależne od wersji aplikacji i pochodzą z
`resources/translations/metadata.json`. Instalacja paczki:
`python -m app.translation_installer dist/translations/pl_PL-1.0.0.zip`.
Pakiety trafiają do `~/.config/QuickFile/translations/<id>` i są scalane z
wbudowanym plikiem: klucze z paczki wygrywają, brakujące pochodzą z aplikacji.
Format opisuje `docs/architecture/translations.md`.

Paczki ikon, obrazów i dźwięków buduje:

```bash
python scripts/build_resource_package.py --all
python scripts/build_resource_package.py icons
python scripts/build_resource_package.py sounds
```

Wersje zasobów są niezależne od wersji aplikacji i pochodzą z
`resources/resource-packages.json`. Instalacja paczki:
`python -m app.resource_installer dist/resources/icons-1.0.1.zip`.
Pakiety trafiają do `~/.config/QuickFile/resources/<id>` i są nakładane plik po
pliku na wbudowane katalogi `resources/icons`, `resources/images` oraz
`resources/sounds`. Format opisuje `docs/architecture/resources.md`.

Publikacja paczek w GitHub Release:

```bash
python scripts/publish_plugin_packages.py --tag v0.21.15 \
    --packages dist/plugins dist/plugins-external \
    --themes dist/themes \
    --translations dist/translations \
    --resources dist/resources \
    --extra-asset dist/app/*.whl
```

Workflow buduje wheel aplikacji (`python -m build --wheel --outdir dist/app`), przekazuje
go przez `--extra-asset` i publikuje `SHA256SUMS` obejmujący wszystkie assety wydania.
Workflow buduje też paczki motywów (`scripts/build_theme_package.py --all`), tłumaczeń
(`scripts/build_translation_package.py --all`) i zasobów
(`scripts/build_resource_package.py --all`) oraz publikuje `theme-index.json`,
`translation-index.json` i `resource-index.json` obok `plugin-index.json`.

Skrypt jest idempotentny i odmawia nadpisania assetu o innym SHA-256. `--dry-run` pokazuje
plan, a `--create-release` tworzy wydanie dla istniejącego tagu. Workflow
`.github/workflows/plugin-release.yml` robi to samo na push tagu `v*` albo ręcznie.

Skrypt publikuje także `plugin-index.json` zbudowany z tych samych paczek i wysyła go
**na końcu**, więc klient nigdy nie zobaczy indeksu wskazującego na brakujący asset.
`id` i `version` pochodzą z `metadata.json` wewnątrz paczki; nazwa pliku musi być równa
`<artifactId>-<version>.zip`. Indeks jest deterministyczny i podlega tej samej kontroli
SHA-256 co paczki. Format opisuje `docs/architecture/plugins/plugins.md`.

Gdy podano `--themes`, skrypt tworzy również `theme-index.json` z tymi samymi polami
(`id`, `version`, `file`, `sha256`, `size`) i wysyła go po paczkach motywów. Klient czyta
ten indeks z tagu wybranego przez kanał aktualizacji i instaluje tylko nowsze wersje
zainstalowanych motywów. Format opisuje `docs/architecture/themes.md`.

Gdy podano `--translations`, skrypt tworzy `translation-index.json` w tym samym formacie
i wysyła go po paczkach tłumaczeń. Klient instaluje tylko nowsze wersje języków, które są
już dostępne (wbudowane albo zainstalowane), a pobranie weryfikuje rozmiarem i SHA-256.
Format opisuje `docs/architecture/translations.md`.

Gdy podano `--resources`, skrypt tworzy `resource-index.json` w tym samym formacie
i wysyła go po paczkach zasobów. Klient aktualizuje tylko rodziny już dostępne
(`icons`, `images`, `sounds`), wyłącznie gdy wersja w feedzie jest ściśle
nowsza. Format
opisuje `docs/architecture/resources.md`.

Wydanie beta: ustaw `__version__` i `pyproject.toml` na wersję wstępną PEP 440
(np. `0.22.0b1`), zrób commit i wypchnij tag `v0.22.0b1`. Workflow wykrywa
wersję wstępną i tworzy GitHub Release jako **prerelease**, więc kanał
stabilny (`/releases/latest`) jej nie zobaczy. Tag `v0.22.0-beta.1` też jest
akceptowany i normalizowany do `0.22.0b1`.

## Aktualizacje wtyczek zewnętrznych

Aktualizacja jest jawną akcją; aplikacja nie sprawdza nic w tle. Domyślny feed to
`plugin-index.json` z najnowszego wydania GitHub. `--feed` przyjmuje `https` albo `file`
(test, mirror offline); `http` jest odrzucane.

```bash
python -m app.plugin_updater check [--feed URL] [--json]
python -m app.plugin_updater update <plugin-id> [--feed URL] [--version WERSJA]
python -m app.plugin_updater rollback <plugin-id>
```

`update` pobiera paczkę do katalogu tymczasowego i sprawdza rozmiar oraz SHA-256 **przed**
instalacją; instaluje przez ten sam instalator co ręczna instalacja i nie usuwa starej
wersji. `rollback` zmienia nazwę najwyższej wersji na `<wersja>.disabled`, więc po restarcie
aktywna jest poprzednia. Te same operacje są dostępne w Ustawieniach na zakładce
**Plugins**, razem z włączaniem i wyłączaniem całej wtyczki (`<artefakt>.disabled`).
Szczegóły: `docs/architecture/plugins/plugins.md`.

## Najczęstsze pułapki

| Objaw | Przyczyna | Rozwiązanie |
|---|---|---|
| `ModuleNotFoundError: PyQt6` | systemowy Python 3.9 | `direnv allow`, sprawdź `which python` |
| testy wiszą | stara wersja pluginu uruchamiająca `pip` | zaktualizuj gałąź; ładowanie pluginów nie instaluje zależności |
| `attempted relative import with no known parent package` | import relatywny w `plugin.py` | użyj płaskiego importu (`from tasks import ...`) |
| brak motywów/tłumaczeń | uruchomienie z innego katalogu roboczego | uruchamiaj z katalogu projektu; zasoby są w `resources/` |
