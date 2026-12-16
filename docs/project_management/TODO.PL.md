# Lista zadań (TODO)

Bieżące zadania i rzeczy odłożone. Pełna historia ukończonych prac znajduje się
w [`TODO-archive.PL.md`](TODO-archive.PL.md).

## Otwarte

- [ ] **Feature: Weryfikacja podpisywania i notaryzacji binariów** (zablokowane):
    - Dodać certyfikaty Windows/macOS i sekrety repozytorium, a następnie sprawdzić pełną ścieżkę podpisywania w wydaniu.
    - Kod i workflow są gotowe: `scripts/package_builder/sign_binary.py`, `.github/workflows/plugin-release.yml`, opis `docs/architecture/code-signing.md`. Bez sekretów build pozostaje niepodpisany, a niekompletne sekrety kończą job błędem.
    - Blokada: oczekiwanie na certyfikaty i sekrety dostarczone przez użytkownika.

- [ ] **Feature: Wybór ikony aplikacji w Ustawieniach** (odłożone, niepilne):
    - Dodać w **Ustawienia → Appearance** wybór ikony aplikacji spośród wbudowanych wariantów `resources/icons/app_icon*.ico` oraz dostarczonych ikon 3D `app_icon_3d_*` (PNG/JPG), a także możliwość wskazania własnego pliku obrazu.
    - Wybraną ikonę zapisywać w konfiguracji i stosować w głównym oknie oraz jako ikonę aplikacji; przy braku wyboru pozostaje `app_icon.ico`.

- [ ] **Plugin: FTP/SFTP Client**:
    - Etap 1 (0.21.102) ukończony: profile połączeń, przeglądanie FTP/FTPS w istniejących panelach, hasła tylko w pamięci sesji, ochrona operacji lokalnych. Szczegóły: `docs/architecture/plugins/ftp-filesystem.md`.
    - Etap 2 (0.21.103) ukończony: pobieranie i wysyłanie plików oraz katalogów przez F5/menu Kopiuj, tworzenie brakujących katalogów, nadpisywanie i pomijanie kolizji, limit prędkości, pauza, anulowanie i pliki tymczasowe.
    - Etap 3 (0.21.104) ukończony: tworzenie katalogu, zmiana nazwy i trwałe usuwanie z potwierdzeniem bezpośrednio w panelu zdalnym, z obsługą drzew katalogów, kolizji nazw i anulowania.
    - Etap 4 (0.21.105) ukończony: przenoszenie między panelem lokalnym i zdalnym (F6), z kopiowaniem przed usunięciem źródła, zachowaniem pominiętych kolizji i ochroną korzeni.
    - Etap 5 (0.21.106) ukończony: zaszyfrowany magazyn haseł (envelope encryption: scrypt + AES-256-GCM), opt-in per profil, blokowanie magazynu, brak zapisu haseł w `settings.json`.
    - Etap 6 (0.21.107) ukończony: UI zarządzania magazynem haseł (`Options → Manage Saved Passwords...`) — tworzenie, odblokowywanie, lista profili, usuwanie wpisów i całego magazynu oraz zmiana hasła głównego.
    - Etap 7 (0.21.108) ukończony: provider SFTP (`paramiko`) w wtyczce 1.3.0 — logowanie hasłem, listowanie, transfery z postępem/pauzą/anulowaniem, operacje zdalne oraz weryfikacja klucza hosta TOFU w `~/.config/QuickFile/known_hosts` z odrzucaniem zmienionego klucza.
    - Etap 8 (0.21.110) ukończony: otwieranie plików zdalnych w podglądzie i edytorze przez prywatną kopię tymczasową, wysyłanie zapisu z edytora z powrotem na serwer, wykrywanie konfliktów rozmiaru/czasu modyfikacji i sprzątanie kopii po zamknięciu okna lub aplikacji.
    - Etap 9 (0.21.111) ukończony: automatyczna blokada magazynu haseł po bezczynności — ustawienie `remote_vault_auto_lock_minutes` (domyślnie 15 min, 0 wyłącza), filtr aktywności na `QApplication`, komunikat w pasku stanu i zatrzymanie licznika przy zamknięciu aplikacji.
    - Kolejny etap: integracja z systemowym keychainem (Windows Credential Manager, macOS Keychain, Linux Secret Service).

- [ ] **Plugin: Cloud Integration**:
    - Stworzenie pluginu do integracji z popularnymi chmurami (np. Dropbox, Google Drive).

## Poza zakresem

- **Tworzenie archiwów RAR** — oficjalny enkoder jest komercyjny, a licencja nie pozwala dołączać go do aplikacji. Obsługiwane jest tylko wypakowywanie; szczegóły w `docs/rar-support-notes.md`.
- **Zabezpieczenie kodu źródłowego** — zamknięte jako nieaktualne. Projekt jest objęty GPLv3, a źródła są publiczne, więc ukrywanie kodu nie jest spójne z przyjętą licencją. Binaria PyInstaller są już budowane, a ochrona integralności wydania jest śledzona jako podpisywanie binariów.

## Ostatnio ukończone

- [x] **0.21.111 — automatyczna blokada magazynu haseł**: nowa strona `Remote Connections` w ustawieniach z limitem bezczynności (domyślnie 15 minut, 0 wyłącza). `RemoteVaultAutoLock` nasłuchuje realnych zdarzeń użytkownika na `QApplication`, restartuje licznik i po jego upływie blokuje magazyn oraz pokazuje komunikat w pasku stanu. Zamknięcie aplikacji usuwa filtr i zatrzymuje licznik. Testy: `tests/unit/test_remote_auto_lock.py`, `tests/unit/test_settings_dialog_layout.py`, `tests/unit/test_settings_merge.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.110 — otwieranie plików zdalnych**: dwuklik/Enter oraz F3 otwierają zdalny plik w podglądzie, a F4 w edytorze; plik jest pobierany do prywatnego katalogu `quickfile-remote-*` (`0700`), a do wtyczek trafia wyłącznie lokalna ścieżka. Zapis edytora jest wykrywany przez `QFileSystemWatcher` i wysyłany przez plik `.qfpart-*` z `remove()`/`rename()`, a zamknięcie edytora opróżnia oczekującą zmianę. Konflikt rozmiaru/czasu modyfikacji lub usunięcie pliku na serwerze wymaga potwierdzenia nadpisania; odmowa zostawia lokalną kopię. Anulowanie hasła, błąd pobrania i brak wtyczki sprzątają katalog tymczasowy. Testy: `tests/unit/test_remote_documents.py`, `tests/unit/test_remote_view.py`, `tests/unit/test_dialog_handler.py`, `tests/unit/test_application_logic_handler.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.109 — synchronizacja wersji pakietu**: `pyproject.toml` ma wersję zgodną z `__version__.py` (0.21.109), więc koło pip i metadane pakietu nie zostają w tyle za wydaniem; dodano test pilnujący zgodności obu wersji. Testy: `tests/unit/test_version_consistency.py`.
- [x] **0.21.108 — provider SFTP**: wtyczka `org.quickfile.ftp_filesystem` 1.3.0 obsługuje `sftp://` przez `paramiko`: logowanie hasłem (bez kluczy SSH i agenta), listowanie z metadanymi i UTF-8, pobieranie i wysyłanie fragmentami z postępem, pauzą i anulowaniem, `mkdir`/`rename`/`remove` oraz ponowne łączenie po błędzie. Klucz hosta jest sprawdzany wobec `~/.ssh/known_hosts` i `~/.config/QuickFile/known_hosts` (TOFU zapisywane atomowo z `0600` po udanym logowaniu; zmieniony klucz kończy się `RemoteAuthenticationError` przed wysłaniem hasła). Testy: `tests/unit/test_sftp_provider.py`, `tests/unit/test_ftp_filesystem_plugin.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.107 — UI zarządzania magazynem haseł**: `Options → Manage Saved Passwords...` z tworzeniem i odblokowywaniem magazynu, listą profili bez wyświetlania haseł, usuwaniem pojedynczych wpisów i całego magazynu (również zablokowanego) oraz zmianą hasła głównego bez ponownego szyfrowania sekretów. Testy: `tests/unit/test_vault_management_dialog.py`, `tests/unit/test_vault_password_dialog.py`, `tests/unit/test_dialog_handler.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.106 — zaszyfrowany magazyn haseł FTP**: osobny plik `~/.config/QuickFile/secrets.vault` z szyfrowaniem kopertowym (losowy DEK AES-256-GCM zawijany kluczem z hasła głównego przez scrypt), uwierzytelnianie nagłówka jako AAD, atomowy zapis z uprawnieniami `0600`, opt-in per profil w dialogu połączenia, odblokowywanie przy pierwszym użyciu, blokada z menu Options i przy zamykaniu sesji oraz ochrona przed pętlą po odrzuceniu zapisanego hasła. Testy: `tests/unit/test_remote_vault.py`, `tests/unit/test_remote_session.py`, `tests/unit/test_remote_view.py`, `tests/unit/test_vault_password_dialog.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.105 — przenoszenie FTP**: F6/menu Przenieś między panelem lokalnym i zdalnym; transfer wykonuje się przed usunięciem źródła, pominięte kolizje zostają na miejscu, katalogi źródłowe są usuwane od najgłębszych, a korzeń zdalny i lokalny korzeń systemu plików są chronione. Testy: `tests/unit/test_remote_transfer.py`, `tests/unit/test_remote_transfer_dialog.py`, `tests/unit/test_dialog_handler.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.104 — operacje zdalne FTP**: tworzenie katalogu, zmiana nazwy i trwałe usuwanie z potwierdzeniem w panelu zdalnym; rekurencyjne usuwanie drzew (`DELE` przed `RMD`), kolizje nazw, ochrona korzenia, anulowanie i odświeżanie paneli. Testy: `tests/unit/test_remote_operations.py`, `tests/unit/test_dialog_handler.py`, `tests/unit/test_task_queue_manager.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.103 — transfery FTP**: pobieranie i wysyłanie plików oraz katalogów między panelem lokalnym i zdalnym przez F5/menu Kopiuj; okno z limitem prędkości, pauzą i anulowaniem; tworzenie katalogów, obsługa kolizji i pliki tymczasowe `.qfpart-*`. Testy: `tests/unit/test_remote_transfer.py`, `tests/unit/test_ftp_filesystem_plugin.py`, `tests/unit/test_remote_transfer_dialog.py`; opis: `docs/architecture/plugins/ftp-filesystem.md`.
- [x] **0.21.100 — Advanced Archive Support (7z)**: wbudowana wtyczka `org.quickfile.sevenzip_archiver` 1.0.0 tworzy i wypakowuje `.7z` przez `py7zr`, z ustawieniami LZMA2/Store, postępem, pauzą, anulowaniem i ochroną przed zip-slip. Testy: `tests/unit/test_sevenzip_archiver_plugin.py`; opis: `docs/architecture/plugins/sevenzip-archiver.md`.
- [x] **0.21.99 — ikona okna głównego**: `MainWindow` ładuje istniejący `resources/icons/app_icon.ico` zamiast nieistniejącego `app_icon.png`; regresja pokryta przez `tests/unit/test_main_window_icon.py`.
- [x] **0.21.98 — ikony 3D i zrzut ekranu**: dodano sześć wariantów ikon 3D w `resources/icons`, podniesiono rodzinę zasobów `icons` do 1.0.1, dodano `scripts/generate_screenshot.py` i zrzut w `docs/screenshots/application-main-window.png`.
- [x] **0.21.97 — długie ścieżki**: obsługa długich ścieżek rozszerzona na wyszukiwanie, sumy kontrolne, dzielenie i scalanie plików oraz podgląd i edytor.
