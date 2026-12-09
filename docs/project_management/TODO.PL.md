# Lista zadań (TODO)

## Główne funkcje do zaimplementowania

- [ ] **Architecture**:
    - Każdy plugin powinien mieć w `metadata.json` sekcję np.:
    ```json
        [dependencies]
        python = ["send2trash==1.8.3"]
    ```
    która niezależnie dla konkretnego pakietu określa bibliotekę i jej konkretną wersje. Pluginy nie mogą używać wspólnego środowiska `.venv` czy `devShell`.
    Eliminuje się też w ten sposób problem kiedy różne pakiety używają tej samej biblioteki ale innej jej wersji.

- [x] **Feature: Ikony katalogów i plików**:
    - Można dodać implementacje aby ikona pliku na liście była zależna od grupy do której należy typ tego pliku. Np.:
        - pliki testowe
        - dokumenty
        - pliki kodu źródłowego
        - pliki binarne
        - multimedia: grafika
        - multimedia: video
        - multimedia: audio
        - inne.
    - Zaimplementowano katalog `file_type_groups.json` w pluginie `flat_view` 1.0.5 z grupami `tests`, `code`, `documents`, `images`, `video`, `audio`, `archives`, `binaries`, `other` oraz `folder`.
    - Ikony SVG są tintowane kolorem `icon_color` (lub `foreground`) motywu, a przy braku pliku używany jest `QFileIconProvider`.
    - Testy: `tests/unit/test_flat_view_icons.py`; specyfikacja: `docs/architecture/file-browser/file-icons.md`.

- [x] **Feature: Tło i obramowanie otwartego menu**:
    - Tło rozwiniętego menu programu powinno mieć inny (jaśniejszy) kolor niż tło głównego okna aplikacji, czyli górne paski (toolbar) oraz tło paneli plików. Dzięki temu zawartość otwartego menu będzie wyraźnie widoczna.
    - Rozważyć dodanie obramowania rozwiniętego menu, aby jeszcze lepiej oddzielić je od tła aplikacji.
    - Zaimplementowano `menu_background` i `menu_border` w `resources/themes/*/palette.json` oraz reguły `QMenu`, `QMenu::item`, `QMenu::item:selected` i `QMenu::item:disabled` w `style.qss` każdego motywu.
    - Testy: `tests/unit/test_theme_menu_style.py`; specyfikacja: `docs/architecture/themes.md`.

- [x] **Feature: Otwieranie pliku klawiszem Enter**:
    - W panelu menedżera plików klawisz `Enter` uruchamia zaznaczony plik programem skojarzonym z jego typem w systemie operacyjnym (`os.startfile` na Windows, `open` na macOS, `xdg-open` na Linuksie).
    - Wykorzystano istniejącą abstrakcję `FileAssociationManager` i akcję `FileAction.SYSTEM_DEFAULT` w `ApplicationLogicHandler.open_file_with_system_default`.
    - Dla katalogów `Enter` nadal wchodzi do katalogu. Dwuklik również otwiera plik programem systemowym; wbudowany podgląd i edytor pozostają dostępne przez `F3`/`F4` i menu.
    - Testy: `tests/unit/test_flat_view_enter.py`, `tests/unit/test_open_file_system_default.py`.
    
- [x] **Feature: Sprawdzanie aktualizacji aplikacji** (pierwszy etap):
    - **Pomoc → Sprawdź aktualizacje** odpytuje GitHub Releases API o najnowsze oficjalne wydanie, porównuje je z `__version__` i pokazuje numer nowszej wersji oraz link do strony wydania. Sprawdzanie działa w tle, nic nie pobiera ani nie instaluje i nie uruchamia się automatycznie przy starcie.
    - Implementacja: `app/update_checker.py`, `utils/update_check_dialog.py`; testy: `tests/unit/test_update_checker.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Pobieranie paczki wydania z weryfikacją SHA-256** (drugi etap):
    - Po wykryciu nowszej wersji okno proponuje pobranie `QuickFile-<wersja>-py3-none-any.whl`. Wydanie publikuje wheel oraz manifest `SHA256SUMS` obejmujący wszystkie assety. Aplikacja pobiera manifest, wybiera dokładnie jedną paczkę dla wersji, zapisuje ją do pliku tymczasowego i przenosi na docelową nazwę dopiero po zgodności sumy SHA-256. Błąd transmisji nie zostawia częściowego pliku.
    - Implementacja: `app/release_manifest.py`, `app/release_download.py`, `utils/update_check_dialog.py`; publikacja: `scripts/publish_plugin_packages.py --extra-asset`, workflow `plugin-release.yml`; testy: `tests/unit/test_release_download.py`, `tests/unit/test_publish_plugin_packages.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Instalowanie pobranej aktualizacji aplikacji** (trzeci etap):
    - Po pobraniu i weryfikacji paczki okno sprawdza rodzaj instalacji. W kopii zarządzanej przez pip proponuje instalację i w tle uruchamia `python -m pip install --upgrade --no-deps --no-index <wheel>`; po sukcesie prosi o ponowne uruchomienie aplikacji. Kopie źródłowe, Nix, PyInstaller i nieznane instalacje nie uruchamiają pip — okno pokazuje miejsce zapisania paczki i prosi o instalację ręczną.
    - Implementacja: `app/update_installer.py`, `utils/update_check_dialog.py`; testy: `tests/unit/test_update_installer.py`, `tests/unit/test_update_checker.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Kanał aktualizacji beta** (czwarty etap):
    - Ustawienie `update_channel` w **Ustawienia → Updates** wybiera kanał stabilny lub beta. Stabilny korzysta z `/releases/latest`, beta z listy wydań i wybiera najwyższą wersję łącznie z prerelease. Tagi są normalizowane do PEP 440 (`v0.22.0-beta.1` → `0.22.0b1`), a skrypt publikujący oznacza takie wydania jako prerelease.
    - Implementacja: `app/update_checker.py`, `utils/settings_dialog.py`, `utils/update_check_dialog.py`, `scripts/publish_plugin_packages.py`; testy: `tests/unit/test_update_checker.py`, `tests/unit/test_settings_dialog_layout.py`, `tests/unit/test_publish_plugin_packages.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Motywy użytkownika i paczki motywów** (piąty etap):
    - `ThemeManager` odkrywa motywy z `resources/themes` i `~/.config/QuickFile/themes`; motyw użytkownika o tym samym id zastępuje wbudowany. Dodano format paczki (`metadata.json`, `palette.json`, `style.qss`, opcjonalny `file_styles.json`), instalator z walidacją i atomową podmianą oraz `scripts/build_theme_package.py`.
    - Implementacja: `app/theme_manager.py`, `app/theme_installer.py`, `scripts/build_theme_package.py`; testy: `tests/unit/test_theme_manager.py`, `tests/unit/test_theme_installer.py`, `tests/unit/test_build_theme_package.py`; opis: `docs/architecture/themes.md`.
- [x] **Feature: Feed i aktualizacja motywów z UI** (szósty etap):
    - Każde wydanie publikuje paczki motywów i `theme-index.json` (osobno od `plugin-index.json`). Feed jest czytany dla tagu wybranego przez kanał aktualizacji; aktualizowane są tylko zainstalowane motywy, wyłącznie gdy wersja w feedzie jest ściśle nowsza. Pobranie jest weryfikowane rozmiarem i SHA-256, tożsamość paczki musi zgadzać się z feedem, a instalacja trafia do katalogu użytkownika. Przycisk **Ustawienia → Appearance → Check for Theme Updates** pokazuje listę i pyta przed instalacją.
    - Implementacja: `app/theme_updater.py`, `utils/theme_update_dialog.py`, `app/theme_installer.py`, `utils/settings_dialog.py`, `scripts/publish_plugin_packages.py`; testy: `tests/unit/test_theme_updater.py`, `tests/unit/test_theme_update_dialog.py`, `tests/unit/test_publish_plugin_packages.py`; opis: `docs/architecture/themes.md`.
- [x] **Feature: Paczki i aktualizacja tłumaczeń** (siódmy etap):
    - Każde wydanie publikuje paczki języków i `translation-index.json` (obok indeksów pluginów i motywów). Paczka zawiera `metadata.json` i `translations.json`; instalacja trafia do `~/.config/QuickFile/translations/<id>`, a `TranslationManager` scala ją z wbudowanym plikiem — klucze z paczki wygrywają, brakujące pochodzą z aplikacji. Feed jest czytany dla tagu wybranego przez kanał aktualizacji; aktualizowane są tylko języki już dostępne, wyłącznie gdy wersja w feedzie jest ściśle nowsza. Pobranie jest weryfikowane rozmiarem i SHA-256, a tożsamość paczki musi zgadzać się z feedem. Przycisk **Ustawienia → General → Check for Translation Updates** pokazuje listę i pyta przed instalacją; nowe teksty obowiązują po restarcie.
    - Implementacja: `app/translation_installer.py`, `app/translation_updater.py`, `utils/translation_update_dialog.py`, `app/translation_manager.py`, `utils/settings_dialog.py`, `scripts/build_translation_package.py`, `scripts/publish_plugin_packages.py`; testy: `tests/unit/test_translation_installer.py`, `tests/unit/test_translation_updater.py`, `tests/unit/test_translation_update_dialog.py`, `tests/unit/test_translation_manager.py`, `tests/unit/test_build_translation_package.py`, `tests/unit/test_publish_plugin_packages.py`; opis: `docs/architecture/translations.md`.
- [x] **Feature: Paczki i aktualizacja ikon i obrazów** (ósmy etap):
    - Każde wydanie publikuje paczki zasobów (`icons`, `images`) i `resource-index.json` (obok indeksów pluginów, motywów i tłumaczeń). Paczka zawiera `metadata.json` i pliki obrazów; instalacja trafia do `~/.config/QuickFile/resources/<id>`, a `get_resource_path()` nakłada ją plik po pliku na wbudowane katalogi — motywy, tłumaczenia, `.ui` i konfiguracja nie są aktualizowane tą drogą. Feed jest czytany dla tagu wybranego przez kanał aktualizacji; aktualizowane są tylko rodziny już dostępne, wyłącznie gdy wersja w feedzie jest ściśle nowsza. Pobranie jest weryfikowane rozmiarem i SHA-256, a tożsamość paczki musi zgadzać się z feedem. Przycisk **Ustawienia → Appearance → Icons and Images → Check for Resource Updates** pokazuje listę i pyta przed instalacją; nowe pliki obowiązują po restarcie.
    - Implementacja: `app/resource_installer.py`, `app/resource_updater.py`, `utils/resource_update_dialog.py`, `utils/resource_path.py`, `utils/settings_dialog.py`, `scripts/build_resource_package.py`, `scripts/publish_plugin_packages.py`; testy: `tests/unit/test_resource_installer.py`, `tests/unit/test_resource_updater.py`, `tests/unit/test_resource_update_dialog.py`, `tests/unit/test_resource_path.py`, `tests/unit/test_build_resource_package.py`, `tests/unit/test_publish_plugin_packages.py`; opis: `docs/architecture/resources.md`.
- [x] **Feature: Paczki i aktualizacja dźwięków** (dziewiąty etap):
    - Rodzina `sounds` dołączyła do `icons` i `images`: `resource-index.json` publikuje też `sounds-<wersja>.zip`, a instalator przyjmuje wyłącznie sufiksy audio (`.wav`, `.ogg`, `.mp3`, `.flac`) dla tej rodziny i wyłącznie sufiksy obrazów dla `icons`/`images`. `get_resource_path()` nakłada dźwięki plik po pliku, więc powiadomienia korzystają z zaktualizowanych plików po restarcie. Przycisk w Ustawieniach to teraz **Appearance → Icons, Images and Sounds → Check for Resource Updates**.
    - Implementacja: `utils/resource_path.py`, `app/resource_installer.py`, `resources/resource-packages.json`, `utils/settings_dialog.py`; testy: `tests/unit/test_resource_path.py`, `tests/unit/test_resource_installer.py`, `tests/unit/test_build_resource_package.py`; opis: `docs/architecture/resources.md`.
- [x] **Feature: Zarządzanie zainstalowanymi zasobami** (dziesiąty etap):
    - Grupa **Appearance → Icons, Images and Sounds** pokazuje wersje wbudowane i zainstalowane dla każdej rodziny oraz pozwala przywrócić wbudowane zasoby po potwierdzeniu. Usuwane są wyłącznie katalogi rodzin `icons`, `images` i `sounds`; nieznane katalogi i dane użytkownika pozostają nietknięte. Zmiana obowiązuje po restarcie.
    - Implementacja: `app/resource_installer.py`, `utils/settings_dialog.py`; testy: `tests/unit/test_resource_installer.py`, `tests/unit/test_settings_dialog_layout.py`; opis: `docs/architecture/resources.md`.
- [x] **Feature: Kompletne binarium PyInstaller**:
    - `scripts/package_builder/build_app.py` buduje katalog (`--onedir`, domyślnie) albo pojedynczy plik (`--onefile`), dołącza `ui/`, `resources/` i `plugins/` oraz ukryte importy wymagane przez dynamicznie ładowane wtyczki (`utils.encoding`, `utils.icon_manager`, `PyQt6.QtMultimedia`, `pygments.lexers`). Obsługuje `--dry-run`, `--console`, `--dist` i `--work`. Testy: `tests/unit/test_build_app.py`; opis: `BUILDING.md`.
- [x] **Decyzja: `.ui` i konfiguracja poza feedem zasobów**:
    - Pliki `.ui` są związane z kodem Pythona, który je ładuje, więc podróżują z aplikacją (wheel i binarium), a `ui` nie jest rodziną zasobów i nie jest nakładane z katalogu użytkownika. `settings.json` jest scalany przy starcie: nowe klucze dostają wartości domyślne, a zapisane wybory użytkownika wygrywają, więc osobny feed konfiguracji nie jest potrzebny. Opis: `docs/architecture/configuration.md`; testy: `tests/unit/test_settings_merge.py`, `tests/unit/test_resource_path.py`, `tests/unit/test_resource_installer.py`.
- [x] **Feature: Archiwa binariów Linux, Windows i macOS w wydaniu**:
    - `scripts/package_builder/archive_binary.py` pakuje build PyInstaller do deterministycznego archiwum: Linux i macOS jako `.tar.gz`, Windows jako `.zip`. Linux zawiera katalog `QuickFile/` z bitem wykonywalnym, macOS pełny `QuickFile.app`, Windows `QuickFile/` z `QuickFile.exe`. `scripts/package_builder/smoke_binary.py` uruchamia każdy build z tymczasowym `HOME` i sprawdza, czy aplikacja doszła do głównego okna. Workflow `.github/workflows/plugin-release.yml` buduje trzy platformy w macierzy, publikuje archiwa razem z kołem aplikacji i dopisuje je do `SHA256SUMS`. Testy: `tests/unit/test_archive_binary.py`, `tests/unit/test_smoke_binary.py`; opis: `BUILDING.md`.
- [x] **Feature: Aktualizacje binarne PyInstaller** (pierwszy etap):
    - Build PyInstaller jest rozpoznawany po `sys.frozen`. Okno **Pomoc → Sprawdź aktualizacje** pobiera wtedy archiwum bieżącej platformy zamiast wheelu: `app.release_assets.archive_name` wylicza nazwę `QuickFile-<wersja>-<system>-<machine>.tar.gz` albo `.zip` tymi samymi regułami co builder, a `download_binary_package` wybiera dokładnie ten plik z `SHA256SUMS` i weryfikuje SHA-256 przed zapisaniem. Po sukcesie okno pokazuje miejsce zapisania i instrukcję dalszego postępowania. Kolejne etapy opisano poniżej. Testy: `tests/unit/test_release_download.py`, `tests/unit/test_update_checker.py`, `tests/unit/test_archive_binary.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Bezpieczny staging aktualizacji binarnej** (drugi etap):
    - Po pobraniu archiwum build PyInstaller wywołuje `app.binary_update.stage_binary_update`. Moduł wyznacza katalog bieżącej instalacji (`QuickFile` na Linuksie/Windows, `QuickFile.app` na macOS), odrzuca zmienione nazwy i buildy `--onefile`, tworzy ukryty katalog stagingowy obok instalacji i waliduje archiwum przed rozpakowaniem: jeden katalog najwyższego poziomu, dozwolone typy wpisów, brak ścieżek absolutnych, `..` i backslashy, dowiązania wyłącznie wewnątrz bundla, limity 50 000 wpisów i 2 GiB. Pliki są zapisywane przed dowiązaniami, uprawnienia i bit wykonywalny są zachowane, a bieżąca instalacja trafia do kopii zapasowej. Każdy błąd usuwa staging i pozostawia instalację nietkniętą; okno pokazuje ścieżki payloadu i backupu. Testy: `tests/unit/test_binary_update.py`, `tests/unit/test_update_checker.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Automatyczne zastosowanie aktualizacji binarnej** (trzeci etap):
    - Po potwierdzeniu restartu `app.binary_update.launch_apply_helper` uruchamia kopię bieżącej instalacji z katalogu `backup` w trybie `--apply-quickfile-update`. Helper czeka na zakończenie procesu nadrzędnego (PID i czas startu przez `psutil`), waliduje manifest `staged.json`, przenosi bieżącą instalację do `previous`, payload na miejsce instalacji i uruchamia nową wersję (`open -n` na macOS, bezpośrednio na Linuksie/Windows). Błąd przeniesienia albo startu przywraca poprzednie pliki i próbuje uruchomić poprzednią wersję; błąd trafia do `apply-error.txt` i okna komunikatu. Po sukcesie `previous` jest usuwany, a przy następnym starcie `cleanup_staged_updates` usuwa katalogi ze stanem `applied` oraz porzucone stagingi bez manifestu starsze niż 24 godziny. Testy: `tests/unit/test_binary_update.py`, `tests/unit/test_update_checker.py`, `tests/unit/test_main_entrypoint.py`; opis: `docs/architecture/update-check.md`.
- [x] **Feature: Warunkowe podpisywanie i notaryzacja binariów** (czwarty etap):
    - `scripts/package_builder/sign_binary.py` podpisuje build tylko wtedy, gdy w środowisku są odpowiednie sekrety; bez nich wydanie pozostaje niepodpisane. Windows dostaje podpis Authenticode (`signtool sign` + `verify`) wszystkich plików `.exe`, `.dll` i `.pyd`, a macOS podpis Developer ID z hardened runtime, notaryzację `notarytool`, przypięcie biletu `stapler` i sprawdzenie `spctl`. Certyfikaty są dekodowane z base64 do plików tymczasowych `0600`, hasła są ukrywane w błędach, a keychain i `.p12`/`.pfx` są usuwane również po niepowodzeniu. Workflow ma kolumnę `signing` w macierzy, sprawdza konfigurację, podpisuje przed archiwizacją i publikuje podpisane archiwa; niekompletne sekrety kończą job błędem. Testy: `tests/unit/test_sign_binary.py`; opis: `docs/architecture/code-signing.md`.
- [ ] **Feature: System aktualizacji** (pozostałe etapy):
    - Dodanie certyfikatów Windows/macOS i sekretów repozytorium oraz weryfikacja pełnej ścieżki podpisywania w wydaniu.

- [ ] **Feature: Wybór ikony aplikacji w Ustawieniach**:
    - Dodać w **Ustawienia → Appearance** wybór ikony aplikacji spośród wbudowanych wariantów `resources/icons/app_icon*.ico` oraz dostarczonych ikon 3D `app_icon_3d_*` (PNG/JPG), a także możliwość wskazania własnego pliku obrazu.
    - Wybraną ikonę zapisywać w konfiguracji i stosować w głównym oknie oraz jako ikonę aplikacji; przy braku wyboru pozostaje `app_icon.ico`. Zadanie nie jest pilne.

- [ ] **Zabezpieczenie kodu źródłowego**:
    - Zabezpieczenie kodu źródłowego aplikacji przed kradzieżą.
    - Dodanie licencji, ukrycie kodu źródłowego co najmniej w wersji beta.

- [x] **Feature Prędkość kopiowania**: Możliwość ustalania maksymalnej prędkości podczas kopiowania plików. Pole **Speed limit** w oknie kopiowania (`0` = bez limitu, jednostka MB/s) przekazuje `speed_limit_bytes_per_second` do wtyczki `copy_operation` 1.0.2. Wtyczka kopiuje fragmentami po 64 KiB i usypia po każdym fragmencie, aby średnia prędkość nie przekroczyła limitu; sen jest dzielony na odcinki 50 ms, dzięki czemu pauza i anulowanie działają również przy bardzo niskim limicie. Testy: `tests/unit/test_copy_speed_limit.py`; opis: `docs/architecture/plugins/plugins.md`.

- [x] **Feature: Windows — długie ścieżki i nazwy plików**:
    - `utils/win_paths.py` dodaje prefiks `\\?\` / `\\?\UNC\` tylko na granicy systemu plików, więc ścieżki dłuższe niż `MAX_PATH` działają bez skracania ani zmiany nazwy pliku. `display_path()` usuwa prefiks z komunikatów i logów. Objęte są: tworzenie pliku/folderu i zmiana nazwy (`file_operations/file_manager.py`), kopiowanie, przenoszenie, trwałe usuwanie/kosz oraz tworzenie i rozpakowywanie ZIP. Nazwy nielegalne w Windows (zarezerwowane typu `CON`, znaki `<>:"/\|?*`, znaki sterujące, końcowa kropka/spacja, > 255 jednostek UTF-16) są odrzucane z komunikatem w języku UI; walidacja działa tylko na Windows. Testy: `tests/unit/test_win_paths.py`, `tests/unit/test_windows_long_paths.py`; job `windows-paths` w CI; opis: `docs/architecture/windows-paths.md`.
    - Objęto również wyszukiwanie, checksumy, dzielenie i scalanie plików oraz podgląd i edytor: długie ścieżki działają w odczycie i zapisie, a wyniki wyszukiwania trafiają do UI bez prefiksu. Podgląd obrazów wczytuje bajty przez ścieżkę rozszerzoną, więc Qt nie otwiera `\\?\` bezpośrednio.

- [x] **Feature: Relaunch with admin rights**: Akcja **Plik → Uruchom ponownie jako administrator** (`file.relaunch_admin`): `pkexec` na Linuksie z zachowaniem zmiennych sesji graficznej, UAC przez `ShellExecuteW` na Windows i `osascript` na macOS. Blokada przy aktywnych zadaniach oraz informacja, gdy aplikacja już działa z uprawnieniami administratora. Specyfikacja: `docs/architecture/admin-relaunch.md`.

- [x] **Feature: Plugin Management UI**: Zakładka **Plugins** w Ustawieniach: lista wtyczek zewnętrznych, sprawdzanie aktualizacji, aktualizacja, **Update all** (jedno sprawdzenie feedu i aktualizacja wszystkich dostępnych wtyczek, z raportem błędów), rollback, włączanie/wyłączanie oraz instalacja z pliku ZIP. Backend: `app/plugin_state.py`, `app/plugin_updater.py`, `app/plugin_management.py`; UI: `utils/plugin_management_page.py`.

- [ ] **Plugin: FTP/SFTP Client**: Stworzenie pluginu do obsługi protokołów FTP/SFTP, pozwalającego na przeglądanie zdalnych serwerów jak lokalnych dysków.

- [ ] **Plugin: Cloud Integration**: Stworzenie pluginu do integracji z popularnymi chmurami (np. Dropbox, Google Drive).

- [x] **Plugin: Advanced Archive Support**: Dodano wbudowaną wtyczkę `org.quickfile.sevenzip_archiver` 1.0.0, która tworzy i wypakowuje archiwa `.7z` przez `py7zr` — bez zewnętrznego programu. Obsługuje ustawienia kompresji LZMA2/Store, postęp, pauzę i anulowanie, a wpisy wychodzące poza katalog docelowy są odrzucane. `py7zr` jest zależnością hosta (`flake.nix`, `requirements.txt`, `pyproject.toml`) i ukrytym importem PyInstallera. Testy: `tests/unit/test_sevenzip_archiver_plugin.py`; opis: `docs/architecture/plugins/sevenzip-archiver.md`. Pakowanie do RAR pozostaje poza zakresem ze względu na licencję.

## Zrobione / Zaimplementowane częściowo

- [x] **Feature: Błędne ścieżki na zakładkach**: Jeżeli zapamiętana w ustawieniach użytkownika któraś ze ścieżek nie jest poprawna to aplikacja wyświetla błąd (popup) podczas uruchamiania aplikacji. Problemem jest, że wiele takich niewłaściwych ścieżek powoduje wielokrotne wyświetlanie popupów. Więc:
  - Taki popup powinien mieć informacje, że jest to błąd pochodzący z zakładki.
  - Być może popup powinno wyświetlać się w momencie aktywacji błędnej zakładki, a nie w momencie uruchamianiaaplikacji.
  - Pytanie jak powinna zachować się zakładka w przypadku nieistniejącej ścieżki? a) Rekurencyjnie przechodzić do wyższego katalogu? b) Przechodzić do głównego katalogu napędu? c) Wyszarzyć listing plików i podświetlić pole od edycji ścieżki na kolor czerwony?

- [x] **Test: Spójność wersji pluginów**: Dodano test, który automatycznie weryfikuje, czy wersja w `metadata.json` zgadza się z nazwą katalogu wersji pluginu.

- [x] **Refactor: Dynamic plugin paths in tests**: Zrefaktoryzowano testy, aby dynamicznie znajdowały ścieżkę do najnowszej wersji pluginu, eliminując problem "sztywno" zakodowanych wersji.

- [x] **Feature: Open Terminal**:
    - Zaimplementowano akcje "Otwórz terminal" i "Otwórz terminal administratora" w bieżącej ścieżce.
    - Dodano możliwość konfiguracji własnych komend terminala w ustawieniach.

- [x] **Refactor, Chore, Cleaning**: Usunięto niepotrzebne, scalone branche lokalne i zdalne.

- [x] **Feature: System powiadomień**:
    - Zaimplementowano system powiadomień wizualnych (dymki/toasty) dla zadań w tle.
    - Dodano powiadomienia dźwiękowe dla statusów zadań (sukces, błąd, anulowanie) oraz dla blokujących okien dialogowych z błędami.
    - Dodano możliwość włączenia/wyłączenia powiadomień dźwiękowych w ustawieniach.
    - Dodano opcjonalne natywne powiadomienia systemowe przez `QSystemTrayIcon.showMessage`, z automatycznym fallbackiem do dymków w aplikacji; opcja `system_notifications_enabled` w Ustawieniach. Specyfikacja: `docs/architecture/notifications.md`.
    - Powiadomienia są tworzone po każdym zakończonym zadaniu (`task_finished`) dla statusów sukcesu, błędu i anulowania, z respektowaniem opcji `notify_on_<typ zadania>`.
    - Strona powiadomień w Ustawieniach pokazuje dostępność zasobnika systemowego i pozwala wysłać powiadomienie testowe wybranym kanałem.
    - Przywrócono dźwięki powiadomień (`success.wav`, `error.wav`, `info.wav`): efekty `QSoundEffect` są tworzone leniwie, a brak backendu audio nie blokuje startu aplikacji.

- [x] **Testowanie (E2E)**:
    - Stworzono solidny fundament pod testy End-to-End przy użyciu `pytest-qt`.
    - Zaimplementowano testy dla kluczowych przepływów użytkownika:
        - Wyszukiwanie plików (`test_search_flow.py`)
        - Kopiowanie (`test_copy_flow.py`)
        - Przenoszenie (`test_move_flow.py`)
        - Usuwanie (`test_delete_flow.py`)
        - Zmiana nazwy (`test_rename_flow.py`)
        - Tworzenie nowego katalogu (`test_new_folder_flow.py`)
        - Synchronizacja katalogów (`test_sync_flow.py`)
    - Naprawiono błędy w środowisku testowym CI (GitHub Actions) związane z zależnościami i logiką testów.

- [x] **Architektura pluginów (Menu)**:
    - Stworzono nowy interfejs `MenuActionPlugin`, który pozwala pluginom na dynamiczne dodawanie własnych akcji do menu głównego aplikacji.
    - Zintegrowano nowy mechanizm z `PluginManager` i `MenuPanel`.
    - Stworzono szkielet pluginu `file_splitter` jako pierwszą implementację tego mechanizmu.

- [x] **Feature: Wbudowany edytor kodu (Plugin)**:
    - Stworzono wtyczkę `standard_editor` (F4) z podstawową funkcjonalnością.
    - **Zaimplementowano**:
        - Kolorowanie składni dla wielu języków (Pygments), zintegrowane z motywami aplikacji.
        - Numerację linii.
        - Pasek narzędzi z podstawowymi akcjami (Zapisz, Cofnij/Ponów, Wytnij/Kopiuj/Wklej).
        - Podstawowe wyszukiwanie tekstu (`Ctrl+F`) i znajdowanie następnego (`F3`).
        - Obsługę kodowań znaków: wykrywanie BOM/UTF-8/kodowania systemowego/Windows-1250/Windows-1252/ISO-8859-2/Latin-1, wybór kodowania wyświetlania oraz konwersję dokumentu z ostrzeżeniem o znakach niereprezentowalnych.
        - Panel `Find and Replace` (`Ctrl+F` / `Ctrl+H`) z opcjami `Find Next`, `Replace`, `Replace All`, `Match case`, `Whole words`, `Regular expression` i `In selection`.
        - `Save As...` (`Ctrl+Shift+S`) z przejęciem nowej ścieżki, aktualizacją tytułu okna i rejestru edytorów.

- [x] **Feature: Zaawansowany wbudowany podgląd plików (F3)**:
    - Znacząco rozbudowano plugin `standard_viewer`, dodając obsługę:
        - **Obrazów**: Wyświetlanie plików graficznych z automatycznym skalowaniem.
        - **Markdown**: Renderowanie sformatowanego tekstu z plików `.md`.
        - **Kodu Źródłowego**: Kolorowanie składni dla wielu języków programowania przy użyciu `Pygments`.
    - Zaimplementowano dynamiczne dopasowanie tła podglądu kodu do motywu aplikacji (jasny/ciemny).
    - Dodano możliwość przełączania między widokiem sformatowanym a surowym tekstem.
    - Dodano zamykanie okna podglądu klawiszem `Esc`.
    - Tryby `Text`, `Markdown` i `Code` są dostępne niezależnie od rozszerzenia pliku; rozszerzenie wybiera tylko tryb początkowy.
    - Zintegrowano podgląd z oknem "Właściwości" i poprawiono błędy związane z fokusem okna.

- [x] **Refactor: System skrótów klawiszowych**:
    - Przeprowadzono gruntowną refaktoryzację systemu skrótów.
    - Usunięto "sztywno" zakodowane skróty, przenosząc je do plików konfiguracyjnych `.json` w `config/shortcuts/`.
    - Stworzono fundament pod obsługę wielu profili skrótów (np. `default.json`, `explorer_like.json`).
    - `KeyboardEventManager` został przepisany, aby dynamicznie obsługiwać skróty z aktywnego profilu.

- [x] **Feature: Budowanie paczek instalacyjnych**:
    - Zaprojektowano i wykonano skrypt/ów do budowy aplikacji jako paczki instalacyjnej (np. przy użyciu `PyInstaller` lub `cx_Freeze`).
    - **Cele**:
        1.  **Dystrybucja binarna**: Stworzenie binarnej, samodzielnej formy aplikacji, aby nie udostępniać kodu źródłowego.
        2.  **Uruchomienie**: Aplikacja jest w pełni uruchamialna z jednego pliku lub katalogu.
        3.  **Pluginy**: Architektura wspiera ładowanie zewnętrznych pluginów z dedykowanego katalogu (`plugins`) w folderze użytkownika lub instalacji.
        4.  **Zasoby**: Paczka zawiera wszystkie niezbędne zasoby (`resources`, `themes`, `translations`, `.ui` files).
        5.  **Konfiguracja**: Aplikacja poprawnie zarządza plikami konfiguracyjnymi zarówno w katalogu instalacji (domyślne), jak i w katalogu domowym użytkownika (spersonalizowane).
  - **Platformy**:
      - [x] **Linux**: Skrypt budujący (`scripts/packaging/build_app.py`) został stworzony i przetestowany.
      - [ ] **Windows**: Skrypt wymaga przetestowania i ewentualnych modyfikacji (np. dodanie ikony, obsługa specyficznych dla Windows
        bibliotek DLL).

- [x] **Plugin operacji dla Windows**: Stworzono dedykowany plugin `org.quickfile.windows_operations`, który obsługuje kopiowanie,
  przenoszenie i usuwanie plików na systemie Windows, wykorzystując prefiks `\\?\` do obsługi długich ścieżek.

- [x] **Pasek nawigacyjny w panelu**: Dodano pasek małych przycisków funkcyjnych na górze każdego panelu przeglądarki plików. Przyciski:
    - `...` (Go Up): Przejdź do katalogu nadrzędnego.
    - `~` (Home): Przejdź do katalogu domowego.
    - `/` (Root): Przejdź do katalogu głównego napędu.
    - `=` (Equal): Przejdź do ścieżki z drugiego panelu.

- [x] **Ulepszenia panelu kolejki zadań (Queue)**:
    - Dodano przyciski akcji ("Pause/Resume", "Cancel", "More") bezpośrednio w wierszach aktywnych zadań.
    - Dodano kolorowanie wierszy w zależności od statusu zadania (Błąd, Pauza, Ukończone).
    - Przywrócono przyciski czyszczenia listy ("Clear Completed", "Clear Error", "Clear All").
    - Naprawiono problem ze znikającymi zadaniami i brakiem aktualizacji paska postępu.

- [x] **Refaktoryzacja operacji na plikach (Plugin)**: Przeniesiono operacje kopiowania, przenoszenia i usuwania do dedykowanego pluginu
  `org.quickfile.standard_operations`. Naprawiono szereg błędów regresji, w tym wyświetlanie zadań w panelu "Queue" i aktualizację paska
  postępu.

- [x] **Dwukolorowy pasek postępu**: Pasek postępu w oknie dialogowym kopiowania/przenoszenia jest teraz dwukolorowy, reprezentując postęp odczytu i zapisu danych.

- [x] **Uniwersalne okno tworzenia archiwum**: Zaimplementowano `CreateArchiveDialog`, który dynamicznie ładuje dostępne pluginy archiwizujące i pozwala na wybór formatu oraz konfigurację opcji.

- [x] **Plugin do obsługi linków symbolicznych**: Przeniesiono funkcjonalność tworzenia i modyfikowania linków symbolicznych do dedykowanego pluginu `org.quickfile.symlink_manager`.

- [x] **Architektura pluginów**: Zaprojektowano i zaimplementowano system wtyczek, który pozwala na łatwe dodawanie obsługi nowych formatów archiwów, widoków, edytorów atrybutów i innych funkcjonalności.

- [x] **Naprawa skrótów klawiszowych**: Naprawiono błąd, który powodował, że skróty klawiszowe (np. Ctrl+D, Ctrl+Shift+B) przestały działać po refaktoryzacji menu. Zaktualizowano `ShortcutsManager`, aby używał spójnych identyfikatorów akcji.

- [x] **Ulepszone kolorowanie plików**: Dodano obsługę kolorowania specjalnych typów plików (symlinki, hardlinki, pliki ukryte) w widoku płaskim. Zaktualizowano pliki stylów (`file_styles.json`) i logikę delegata.

- [x] **Refaktoryzacja modeli systemu plików**: Stworzono abstrakcyjną klasę bazową `AbstractFileSystemModel` oraz interfejs `ViewModePlugin`. Przeniesiono dotychczasowy widok płaski (`FlatView`) do niezależnego pluginu `org.quickfile.flat_view`. Aplikacja dynamicznie ładuje widok, co umożliwia łatwe dodanie w przyszłości widoku drzewa.

- [x] **Ulepszenie paska narzędzi (Toolbar)**: Stworzono dynamiczny pasek narzędzi, budowany na podstawie pliku konfiguracyjnego `toolbar_layout.json`. Dodano ikony SVG dla wszystkich akcji oraz opcję pokazywania/ukrywania paska w menu "Widok".

- [x] **Zaawansowana edycja atrybutów plików (Plugin)**: Stworzono fundament pod edycję atrybutów w formie pluginu. Zaimplementowano pierwszy plugin (`linux_attribute_editor`) do zmiany właściciela i grupy plików na systemach POSIX.

- [x] **Odtwarzanie logów akcji**: Stworzono skrypt `scripts/replay_actions.py`, który odtwarza zanonimizowane logi akcji użytkownika w bezpiecznej piaskownicy (sandbox), co ułatwia debugowanie. Zintegrowano logowanie z kluczowymi operacjami.

- [x] **Dynamiczne odświeżanie widoku plików**: Zaimplementowano fundament pod dynamiczne odświeżanie. Aplikacja jest odporna na usunięcie katalogu, w którym znajduje się użytkownik (przechodzi w górę). Dodano konfigurowalny interwał odświeżania oraz wskaźnik "spinner" na kartach, na których odbywają się operacje w tle. Naprawiono szereg błędów związanych z wieloma zadaniami i zamykaniem kart.

- [x] **Przebudowa okien dialogowych operacji**: Okna dialogowe kopiowania, przenoszenia i usuwania zostały przebudowane, aby nie blokować interfejsu. Użytkownik może teraz monitorować postęp w otwartym oknie (z opcją "Ukryj") lub od razu dodać zadanie do kolejki w tle. Pasek postępu przy usuwaniu bazuje teraz na rozmiarze plików, a nie na ich liczbie.

- [x] **Zarządzanie kolejką zadań**: Dodano możliwość czyszczenia listy "Queue" z zadań, które mają status "Ukończony" lub "Błąd", a także opcję wyczyszczenia wszystkich zakończonych zadań.

- [x] **Kolejkowanie zadań**: Stworzono system kolejkowania operacji (`TaskQueueManager`) dla kopiowania, przenoszenia, usuwania i synchronizacji. Zadania są wykonywane w tle i widoczne w dedykowanym panelu.

- [x] **Logowanie akcji użytkownika (Debug Feature)**: Zaprojektowano i wdrożono możliwość tworzenia logów wykonywanych czynności (`actions.log`) z pełną anonimizacją ścieżek w celu ochrony prywatności. Stworzono również skrypt do odtwarzania logów.

- [x] **Ulepszenie paska postępu**:
    - Zapewnienie płynnych aktualizacji dla wszystkich operacji.
    - Pełna obsługa błędów z informacją zwrotną dla użytkownika.
    - Implementacja mechanizmu pauzy, wznowienia i anulowania zadań.

- [x] **Rozszerzenie wielowątkowości**: Zastosowanie mechanizmu zadań w tle dla operacji:
    - Synchronizacji katalogów
    - Kopiowania, przenoszenia, usuwania

- [x] **Menu kontekstowe**: Dodano podstawowe menu kontekstowe (prawy przycisk myszy) dla plików i folderów.

- [x] **Odświeżanie listy napędów**: Zaimplementowano dynamiczne odświeżanie listy napędów w pasku nawigacyjnym. Lista jest aktualizowana automatycznie w momencie rozwinięcia menu (kliknięcia), co pozwala na szybki dostęp do nowo zamontowanych urządzeń (np. pendrive).

- [x] **Feature: Dzielenie plików (Plugin)**:
    - Zaimplementowano plugin `file_splitter` umożliwiający dzielenie dużych plików na mniejsze części.
    - Stworzono interfejs użytkownika (`split_dialog.ui`) z opcjami wyboru rozmiaru (predefiniowane i własne) oraz katalogu docelowego.
    - Dodano opcję generowania sumy kontrolnej CRC32 dla podzielonych plików.
    - Operacja jest wykonywana w tle z obsługą paska postępu, pauzy i anulowania.
    - Dodano funkcjonalność łączenia plików (`Join Files`) z weryfikacją sumy kontrolnej CRC32.

- [x] **UI/UX: Ulepszenie przycisków w oknach dialogowych operacji**:
    - Zastąpiono standardowe przyciski w oknach dialogowych (`CopyDialog`, `MoveDialog`, `DeleteDialog`) komponentem `TaskActionsWidget`.
    - Dodano obsługę ikon (Play, Pause, Cancel, More) oraz dynamiczną zmianę stanu (Pauza/Wznów).
