# FTP/SFTP Client

## Cel

Wbudowana wtyczka `org.quickfile.ftp_filesystem` pozwala przeglądać katalogi
oraz pobierać i wysyłać pliki na serwerach FTP, FTPS i SFTP w istniejących
panelach QuickFile — bez osobnego okna przeglądarki zdalnej.

Wtyczka obsługuje **przeglądanie, pobieranie, wysyłanie, kopiowanie,
przenoszenie, synchronizację folderów oraz podstawowe operacje zdalne** dla
wszystkich trzech protokołów. Zdalny panel wyświetla katalogi i pliki, a F5/kopiowanie wykrywa
kierunek: z panelu zdalnego do lokalnego (pobieranie), z lokalnego do
zdalnego (wysyłanie) albo między dwoma panelami zdalnymi (kopiowanie
zdalne strumieniowe bez użycia dysku lokalnego). F6/przenoszenie korzysta
z tej samej ścieżki i usuwa źródło dopiero po skopiowaniu wszystkich plików.
Na zdalnym panelu działają też tworzenie katalogu, zmiana nazwy, zmiana
uprawnień, zmiana właściciela i grupy, podgląd właściwości, obliczanie sum
kontrolnych i trwałe usuwanie z potwierdzeniem. Protokół FTP/FTPS/SFTP nie ma
kosza: dla tych providerów usuwanie elementów zdalnych jest zawsze trwałe, a
katalogi są usuwane razem z zawartością. Provider z koszem (Google Drive)
deklaruje capability `remote.trash` (`Capability.REMOTE_TRASH`) i obsługuje
akcję `trash` oraz okno `Trash...`; host wybiera miękkie usuwanie tylko dla
takiej sesji. Kolumny `Permissions`,
`Owner` i `Group`
pokazują metadane zwrócone przez serwer (FTP/FTPS lub SFTP); brak danych
zostawia komórkę pustą. SFTP obsługuje
logowanie hasłem albo jawnie wskazanym kluczem prywatnym (opcjonalnie
z frazą hasła). Hasła i frazy haseł można opcjonalnie zapisywać
w zaszyfrowanym magazynie z hasłem głównym, a zaufanymi kluczami hostów
oraz certyfikatami FTPS zarządzają okna `Options → Manage SSH Host Keys...`
i `Options → Manage FTPS Certificates...`. Pliki zdalne można otwierać
w edytorze i podglądzie; zapis w edytorze wraca na serwer (patrz „Otwieranie
plików zdalnych”).

## Adres zdalny

Lokalizacja zdalna ma postać:

```
<scheme>://<profil>/<ścieżka>
```

* `<scheme>` — `ftp`, `ftps` lub `sftp`,
* `<profil>` — nazwa profilu z `settings.json`, nie adres serwera,
* `<ścieżka>` — absolutna ścieżka POSIX na serwerze, zawsze zaczynająca się od
  `/`.

Przykłady: `ftp://Work/`, `ftps://Backup/pub/docs`.

W adresie **nigdy** nie ma użytkownika ani hasła. Dzięki temu hasło nie trafia
do ustawień kart, historii, logów ani zrzutów stanu.

Nazwa profilu jest ograniczona do liter, cyfr, kropek, podkreśleń i myślników
(`PROFILE_NAME_PATTERN` w `app/remote/paths.py`). Ścieżka jest normalizowana
leksykalnie; `..` nie wyprowadza panelu powyżej zdalnego katalogu głównego.

## Profile połączeń

Profil zawiera:

| Pole | Znaczenie |
|---|---|
| `name` | nazwa widoczna w adresie i dialogu |
| `protocol` | `ftp`, `ftps` lub `sftp` |
| `host` | nazwa lub adres serwera |
| `port` | port; domyślnie 21 dla FTP/FTPS i 22 dla SFTP |
| `username` | nazwa użytkownika; dla FTP pusta oznacza logowanie anonimowe, dla SFTP pusta używa nazwy zalogowanego użytkownika systemu |
| `start_path` | katalog otwierany po połączeniu |
| `private_key` | opcjonalna ścieżka do klucza prywatnego SSH (tylko SFTP); pusta oznacza logowanie hasłem, agentem albo kluczem z `~/.ssh/config` |
| `use_agent` | czy logować SFTP kluczami z agenta SSH (tylko SFTP, domyślnie `false`) |
| `use_ssh_config` | czy czytać `~/.ssh/config` dla SFTP (tylko SFTP, domyślnie `false`) |

Profile są zapisywane w `settings.json` pod kluczem `remote_profiles`
(`RemoteProfileStore`). **Hasło ani fraza hasła klucza nigdy nie trafiają do
`settings.json`.** W profilu SFTP zapisywana jest wyłącznie ścieżka klucza
(`private_key`, bez sekretu); stare profile bez pól `private_key`, `use_agent`
i `use_ssh_config` ładowane są jako profile hasłowe. `use_agent` i
`use_ssh_config` są dozwolone wyłącznie dla SFTP i domyślnie wyłączone;
`use_agent` razem z `private_key` jest odrzucane podczas walidacji profilu.
Domyślnie hasło lub fraza hasła żyją wyłącznie w pamięci procesu, w obiekcie
połączenia. Użytkownik może jednak włączyć per profil zapis w osobnym,
zaszyfrowanym magazynie (patrz niżej).

Przy starcie aplikacji przywrócone karty zdalne nie pytają od razu o hasło.
Pokazują wpis `..` i czekają na odświeżenie (F5), które wywołuje pytanie o
hasło. Zapobiega to blokowaniu startu serią modalnych okien.

## Dialog połączenia

`File → Remote Connection...` otwiera `RemoteConnectionDialog`:

* wybór zapisanego profilu lub nowego połączenia,
* nazwa, protokół, serwer, port, użytkownik, ścieżka startowa i hasło,
* dla SFTP dodatkowe pole `Private key file` z przyciskiem `Browse...`
  oraz checkboxy `Use ~/.ssh/config` i `Use SSH agent` (widoczne tylko dla
  SFTP). Wskazanie istniejącego pliku przełącza pole hasła na `Key passphrase:`
  (puste dla klucza bez frazy hasła) i pozwala zapisać frazę w magazynie;
  klucz z `IdentityFile` w `~/.ssh/config` działa tak samo. Bez ścieżki klucza
  i bez klucza w configu profil loguje się hasłem. Brakujący plik klucza jest
  odrzucany komunikatem jeszcze przed zapisaniem profilu. Włączenie
  `Use SSH agent` ukrywa pole klucza, hasła i zapamiętywania sekretu; hasło z
  pola nie jest przekazywane do sesji,
* lista protokołów pochodzi z załadowanych wtyczek `remote_filesystem`, więc
  nie proponuje protokołu, którego nie ma czym obsłużyć,
* zapis profilu można wyłączyć; hasło i fraza hasła nadal nie trafiają do
  `settings.json`,
* checkbox `Remember password in the encrypted vault` (dla profilu z kluczem
  `Remember passphrase in the encrypted vault`) jest domyślnie wyłączony
  i włącza zapis sekretu dopiero po poprawnym otwarciu sesji.

Po zaakceptowaniu host tworzy sesję i — gdy zapis sekretu jest włączony —
zapisuje hasło lub frazę hasła w magazynie (tworząc go najpierw, jeśli nie
istnieje), a następnie otwiera adres w aktywnym panelu. Przy pierwszym
otwarciu panelu profil z niezaszyfrowanym kluczem (z profilu albo z
`IdentityFile` w `~/.ssh/config`) łączy się bez pytania; profil z
zaszyfrowanym kluczem pyta o frazę hasła (`Passphrase for '<profil>':`),
chyba że fraza jest już w magazynie. Profil z `use_agent` łączy się bez
pytania o hasło i nigdy nie używa hasła jako fallbacku. Wpis magazynu jest
wspólny dla profilu: przechowuje hasło albo frazę hasła zależnie od tego, czy
profil ma klucz (`private_key` lub `IdentityFile` z `~/.ssh/config`).

## Zaszyfrowany magazyn haseł

Magazyn (`RemotePasswordVault` w `app/remote/vault.py`) jest osobnym plikiem
`~/.config/QuickFile/secrets.vault`, niezależnym od `settings.json`.

* **Szyfrowanie kopertowe.** Losowy 32-bajtowy klucz danych (DEK) szyfruje
  zawartość magazynu algorytmem AES-256-GCM. DEK jest zawijany przez klucz
  wyprowadzony z hasła głównego przez `scrypt` (N = 2^15, r = 8, p = 1,
  sól 16 B, maxmem 64 MiB). Parametry KDF są zapisane w nagłówku, żeby można
  je było później podnieść bez utraty danych.
* **Uwierzytelnianie nagłówka.** Wersja, nazwa KDF, parametry `n`/`r`/`p`
  i sól są przekazywane jako AAD do AES-GCM zarówno przy zawijaniu klucza, jak
  i przy szyfrowaniu danych. Podmiana któregokolwiek z nich kończy się błędem
  tagu, podobnie jak podmiana ciphertextu.
* **Świeże nonce.** Każdy zapis używa nowego 12-bajtowego nonce. Zmiana hasła
  głównego wymienia tylko sól i zawinięty DEK — dane nie są ponownie
  szyfrowane.
* **Zapis atomowy.** Plik powstaje przez plik tymczasowy w tym samym katalogu,
  `fsync`, `os.replace` i `chmod 0600`. Nieudany zapis sprząta plik tymczasowy.
* **Brak odzyskiwania.** Nie przechowujemy hasha hasła głównego; jego
  poprawność wynika z tagu AES-GCM. Zapomniane hasło główne oznacza utratę
  zapisanych haseł.
* **Blokada.** Po odblokowaniu DEK i odszyfrowane wpisy żyją tylko w pamięci.
  `Options → Lock Saved Passwords` zeruje je i blokuje magazyn; dzieje się to
  również przy zamykaniu wszystkich sesji zdalnych. Kolejne otwarcie profilu z
  zapisanym hasłem pyta o hasło główne (`VaultPasswordDialog`), chyba że
  keychain systemowy je zapamiętał.
* **Automatyczna blokada.** `Settings → Remote Connections` ustawia
  `remote_vault_auto_lock_minutes` (domyślnie 15 minut; `0` wyłącza).
  `RemoteVaultAutoLock` (`app/remote/auto_lock.py`) instaluje filtr zdarzeń na
  `QApplication` i restartuje jednorazowy licznik przy każdym naciśnięciu
  klawisza, kliknięciu myszą, obrocie kółka, przeciągnięciu/upuszczeniu,
  dotknięciu ekranu lub aktywacji okna. Po upływie czasu blokuje magazyn,
  pokazuje komunikat w pasku stanu i dalej pilnuje kolejnego odblokowania.
  Blokada zeruje tylko DEK; sesje już otwarte zachowują hasło w pamięci
  providera do zamknięcia — tak samo jak przy ręcznej blokadzie. Zamknięcie
  aplikacji zatrzymuje licznik i usuwa filtr zdarzeń.
* **Systemowy keychain.** `Settings → Remote Connections` ma opcję
  `remote_vault_use_system_keychain` (domyślnie wyłączoną). Po jej włączeniu
  hasło główne jest zapisywane w keychainie przy tworzeniu, odblokowaniu
  i zmianie hasła, a `VaultKeychain` (`app/remote/keychain.py`) używa go, żeby
  odblokować magazyn bez pytania. Backend jest wybierany jawnie: Windows
  Credential Locker, macOS Keychain albo Freedesktop Secret Service (GNOME
  Keyring, KWallet, ...). Ręczna i automatyczna blokada usuwają wpis, więc po
  bezczynności nadal trzeba podać hasło główne; zamknięcie aplikacji wpisu nie
  usuwa, dzięki czemu kolejne uruchomienie może odblokować magazyn bez
  pytania. Niedostępny lub uszkodzony keychain kończy się zwykłym pytaniem
  o hasło i nigdy nie blokuje dostępu do danych.
* **Klucz profilu.** Wpisy są indeksowane jako `<protokół>:<nazwa małymi
  literami>`, więc hasło (lub fraza hasła klucza SSH) jest związane
  z protokołem i profilem.
* **Odrzucone hasło.** Jeżeli serwer odrzuci zapisane hasło, widok nadal
  przechodzi do zwykłego pytania o hasło zamiast w pętli ponawiać zapisane.
* **Zarządzanie.** `Options → Manage Saved Passwords...` otwiera
  `VaultManagementDialog`. Dialog tworzy magazyn, odblokowuje go hasłem
  głównym, pokazuje listę profili z zapisanymi hasłami (nigdy samych haseł),
  usuwa pojedynczy wpis po potwierdzeniu (dla wpisu OAuth najpierw kasuje go
  lokalnie, a potem próbuje odwołać token przez providera i pokazuje
  ostrzeżenie, jeśli odwołanie się nie udało, bez przywracania wpisu), zmienia
  hasło główne bez ponownego szyfrowania danych i po potwierdzeniu usuwa cały
  plik magazynu. Usunięcie odblokowanego magazynu próbuje odwołać wszystkie
  zapisane tokeny OAuth (błędy trafiają do logu), a usunięcie zablokowanego
  magazynu nadal działa i jest jedyną drogą wyjścia po zapomnieniu hasła
  głównego.

Magazyn chroni przed odczytem plików konfiguracji przez inne konto, wyciekiem
przez backup lub synchronizację dysku oraz kradzieżą nośnika. Nie chroni przed
malware działającym z uprawnieniami użytkownika, keyloggerem ani administratorem
systemu. Opcjonalny keychain przenosi ochronę hasła głównego na konto systemowe:
plik magazynu nadal jest szyfrowany, ale osoba z dostępem do odblokowanego konta
użytkownika może odczytać hasło główne z keychaina. Dlatego opcja jest domyślnie
wyłączona, a każda blokada magazynu usuwa zapisany wpis.

## Otwieranie plików zdalnych

Zdalny adres nigdy nie trafia do `os`, `shutil` ani do lokalnej wtyczki.
Menedżer `RemoteDocumentManager` (`app/remote/documents.py`) pobiera plik do
prywatnego katalogu tymczasowego i dopiero jego lokalną ścieżkę przekazuje
wtyczce podglądu lub edytora. Dzięki temu systemowe skojarzenia plików i
wtyczki nie widzą adresu `ftp://`, `ftps://` ani `sftp://`.

Wejścia:

* dwuklik lub Enter na pliku w panelu zdalnym otwiera podgląd,
* F3 / `Operations → View` otwiera podgląd,
* F4 / `Operations → Edit` otwiera edytor.

Podgląd jest read-only. Edytor dostaje lokalną kopię i może ją zapisywać jak
zwykły plik; menedżer wysyła zmiany z powrotem na serwer.

Pobieranie do otwarcia działa w wątku roboczym `QThreadPool`, więc pętla
zdarzeń Qt pozostaje responsywna. `open_with_progress()` pokazuje modalne okno
`RemoteDownloadDialog` z nazwą pliku, paskiem postępu (znanym lub w trybie
nieokreślonym) i przyciskiem `Cancel`. Zamknięcie okna lub `Cancel` ustawia
żądanie anulowania i zostawia okno widoczne do chwili, gdy provider przerwie
transfer na najbliższym punkcie kontrolnym; podgląd lub edytor otwierają się
w wątku GUI dopiero po udanym pobraniu. Już pobrana kopia jest ponownie
używana bez pokazywania okna.

### Kopia tymczasowa

* Każdy adres zdalny ma własny katalog `quickfile-remote-*` w katalogu
  tymczasowym systemu, tworzony przez `tempfile.mkdtemp` i ustawiany na `0700`.
* Nazwa pliku jest sanityzowana pod kątem Windows (znaki `<>:"/\|?*`, nazwy
  zarezerwowane, końcowe kropki i spacje) z zachowaniem rozszerzenia, żeby
  podświetlanie składni i podgląd nadal rozpoznawały typ pliku.
* Ten sam adres otwarty jednocześnie w podglądzie i edytorze korzysta z jednej
  kopii; nie jest pobierany drugi raz.
* Kopia jest usuwana po zamknięciu ostatniego okna. Jeżeli wysłanie zmian się
  nie udało, kopia zostaje na dysku, żeby nie utracić pracy użytkownika; można
  ją ponownie otworzyć lub zapisać lokalnie.
* Zamknięcie aplikacji wywołuje `flush_pending_uploads()` i usuwa pozostałe
  kopie tymczasowe.

### Zapis z edytora

* `QFileSystemWatcher` obserwuje lokalną kopię; zapis jest wysyłany po 250 ms
  bezczynności, żeby edytor mógł zapisać plik w kilku krokach.
* Zamknięcie okna edytora dodatkowo opróżnia oczekującą zmianę przed
  usunięciem katalogu tymczasowego.
* Wysyłanie korzysta z `upload_file()` do pliku `.qfpart-<losowy>` w tym samym
  katalogu zdalnym, a następnie `remove()` starego pliku i `rename()` pliku
  tymczasowego na docelowy. Nieudane wysłanie usuwa zdalny plik tymczasowy.
* Hash SHA-256 lokalnej kopii zapobiega ponownemu wysłaniu identycznej treści.

### Konflikty

Przy pobraniu zapamiętywany jest rozmiar i czas modyfikacji wpisu zdalnego.
Przed wysłaniem menedżer ponownie listuje katalog nadrzędny:

* zmieniony rozmiar lub czas modyfikacji oznacza konflikt; użytkownik dostaje
  pytanie, czy nadpisać zdalny plik,
* brak wpisu oznacza, że plik usunięto na serwerze; użytkownik może zdecydować,
  czy odtworzyć go swoją wersją,
* odmowa zostawia lokalną kopię i pozwala spróbować ponownie przy następnym
  zapisie; nic nie jest wysyłane po cichu.

Porównanie opiera się na metadanych z providera. Jeżeli serwer nie zwraca czasu
modyfikacji, wykrywany jest tylko konflikt rozmiaru.

### Błędy i anulowanie

* Anulowanie pytania o hasło nie tworzy kopii tymczasowej.
* Anulowanie okna postępu zatrzymuje pobieranie na najbliższym punkcie
  kontrolnym, usuwa katalog tymczasowy i nie otwiera podglądu ani edytora;
  użytkownik widzi komunikat w pasku stanu zamiast okna błędu.
* Błąd pobrania, brak wtyczki podglądu/edytora i błąd otwarcia okna usuwają
  właśnie utworzony katalog tymczasowy.
* Dowiązanie symboliczne z nierozwiązywalnym celem (`is_broken_symlink`) jest
  odrzucane komunikatem o uszkodzonym dowiązaniu, bez pobierania i bez
  tworzenia kopii tymczasowej.
* Błąd wysłania pokazuje komunikat i zostawia lokalną kopię; kolejny zapis
  ponawia próbę.
* `RemoteAuthenticationError` zamyka sesję, więc następna operacja znów
  poprosi o hasło.

### Ograniczenia

* `Save As...` w edytorze zapisuje lokalny plik pod nową ścieżką; zdalny
  oryginał nie jest wtedy aktualizowany.
* Podgląd otwarty równocześnie z edytorem pokazuje treść z chwili otwarcia i
  nie odświeża się automatycznie po wysłaniu zmian.

## Kontrakt wtyczki

* `type`: `remote_filesystem`
* `schemes`: `["ftp", "ftps", "sftp"]`
* `sandboxed`: `false` — wtyczka działa w procesie hosta, bo zwraca żywy obiekt
  połączenia, a nie zadanie IPC

Interfejs `RemoteFileSystemPlugin` z `plugins/base.py`:

* `get_schemes() -> list[str]` — schematy URL obsługiwane przez wtyczkę,
* `create_filesystem(profile: dict, password: str) -> RemoteFileSystem`.

Kontrakt połączenia (`app/plugin_system/api.py`):

* `RemoteFileSystem.listdir(path) -> list[RemoteEntry]` — serializuje wywołania
  blokadą, więc dwie strony panelu mogą współdzielić jedno połączenie,
* `RemoteFileSystem.download_file(remote_path, local_path, progress, checkpoint, offset=0)`
  i `upload_file(local_path, remote_path, progress, checkpoint, offset=0, session=None)` —
  strumieniują jeden plik i raportują każdy zapisany/wysłany fragment;
  `checkpoint` jest wywoływany przed każdym fragmentem, żeby host mógł
  wstrzymać lub anulować transfer. `offset > 0` wznawia przerwany transfer:
  pobieranie dopisuje do istniejącego pliku lokalnego od podanego bajtu,
  a wysyłanie zapisuje istniejący plik zdalny od podanego bajtu zamiast go
  obcinać. Starsze providery bez obsługi `offset` działają dla nowych
  transferów (host przekazuje parametr tylko przy wznawianiu). Provider
  deklarujący capability `remote.resumable_upload` przyjmuje także
  `RemoteUploadSession` w `upload_file()` i `upload_stream()`: zapisuje w niej
  `uri` sesji serwera, potwierdzony `offset` i metadane, dzięki czemu host może
  kontynuować upload po restarcie aplikacji,
* `RemoteFileSystem.download_stream(remote_path, writable, progress, checkpoint, offset=0)`
  i `upload_stream(readable, remote_path, progress, checkpoint, offset=0, session=None)` —
  strumieniują plik bez udziału dysku lokalnego przez obiekt z metodą
  `write(bytes)` albo `read(size)`. `checkpoint` jest wywoływany przed każdym
  fragmentem, a `offset` wznawia zapis od podanej pozycji. Domyślne
  implementacje zgłaszają `RemoteFileSystemError`, więc starsze providery
  nadal obsługują pobieranie i wysyłanie lokalne,
* `RemoteFileSystem.copy_file(source_path, destination_path, progress, checkpoint, offset=0)`
  — kopiuje plik w obrębie jednego providera (tego samego połączenia).
  Provider FTP/FTPS otwiera osobne połączenie dla odczytu źródła, żeby nie
  zablokować wspólnego kanału sterującego; SFTP używa dwóch uchwytów na tej
  samej sesji. `offset` wznawia kopię od podanej pozycji,
* `RemoteFileSystem.set_modified_time(path, timestamp)` — opcjonalna,
  najlepsza możliwa próba ustawienia zdalnego czasu modyfikacji (epoch UTC);
  domyślna implementacja nic nie robi, więc transfer kończy się sukcesem
  również na serwerze bez tej możliwości,
* `RemoteFileSystem.capabilities() -> frozenset[str]` — zbiór stałych
  `Capability` deklarujących opcjonalne zachowanie providera: `remote.trash`
  (kosz), `remote.search` (wyszukiwanie po stronie providera),
  `remote.checksum` (sumy kontrolne z metadanych), `remote.account_info`
  (informacje o koncie i limicie przez `account_info()`), `remote.revoke`
  (odwołanie autoryzacji OAuth przez `revoke_authorization()`),
  `remote.resumable_upload` (trwała sesja uploadu przez parametr `session`),
  `remote.versions` (historia wersji plików), `remote.changes` (strumień
  zmian do odświeżania paneli) i `remote.shared_drives` (zarządzanie Shared
  Drives i ich członkami). Host sprawdza je przez
  `supports_capability(provider, capability)` zamiast pojedynczych metod
  `supports_*`; `supports_trash()` jest wyłącznie zgodnością dla starszych
  providerów (`True` nadal oznacza `remote.trash`). Provider FTP/FTPS/SFTP nie
  deklaruje żadnej z tych capabilities, więc host używa dla niego skanowania
  drzewa, strumieniowego liczenia sum, zwykłego wznawiania z `.qfpart`, nie
  próbuje odwoływać hasła ani odpytuje go o zmiany,
* `RemoteFileSystem.changes_token()` i `list_changes(token, checkpoint)` —
  kontrakt wykrywania zmian po stronie providera (capability `remote.changes`).
  `changes_token()` zwraca nieprzejrzysty token oznaczający bieżący stan zmian,
  a `list_changes()` zwraca `(nowy_token, ścieżki)`; ścieżki to znormalizowane
  absolutne ścieżki zdalne, których dotyczyły zmiany, albo `["/"]`, gdy
  dokładna ścieżka nie jest znana. Domyślne implementacje zgłaszają
  `RemoteFileSystemError`. Host tworzy `RemoteChangesMonitor`
  (`app/remote/changes.py`): przy starcie i otwarciu sesji pobiera token
  bazowy w wątku tła, następnie cyklicznie (`remote_changes_poll_interval`,
  domyślnie 15 s) odpytuje `list_changes()`, pomija sesje bez capability,
  ignoruje błędy (logując je i pobierając ponownie token bazowy) oraz emituje
  `changes_detected(scheme, profile, paths)`. `FolderBrowser` odświeża tylko
  panele tej samej sesji, których bieżąca ścieżka pasuje do zmienionej ścieżki
  (także gdy zmiana dotyczy rodzica lub gdy zmieniono `/`), a `MainWindow`
  zatrzymuje monitor przy zamykaniu,
* `RemotePermission` oraz `RemoteFileSystem.list_permissions(path)`,
  `create_permission()`, `update_permission()` i `delete_permission()` —
  kontrakt uprawnień udostępniania. `RemotePermission` niesie `id`, `type`
  (`user`/`group`/`domain`/`anyone`), `role` (`reader`/`commenter`/`writer`/
  `owner`, a dla Shared Drives także `organizer`/`fileorganizer`),
  `email_address`, `display_name`, `domain`, `deleted`, `pending_owner`,
  `allow_file_discovery`, `expiration_time` (RFC 3339 lub pusty),
  `inherited` i `inherited_from`. `create_permission()` przyjmuje opcjonalne
  `expiration_time` (tylko `user`/`group`), a `update_permission()` —
  `expiration_time` i `remove_expiration`. Domyślne implementacje zgłaszają
  `RemoteFileSystemError`,
* `RemoteFileSystem.transfer_ownership(path, email_address,
  move_to_new_owners_root=False, send_notification_email=True)` — przenosi
  własność wpisu na użytkownika i zwraca jego `RemotePermission` z rolą
  `owner`; domyślna implementacja zgłasza `RemoteFileSystemError`,
* `RemoteFileSystem.list_shared_drives()`, `create_shared_drive(name)`,
  `rename_shared_drive(drive_id, name)`, `delete_shared_drive(drive_id)` oraz
  `list_shared_drive_permissions(drive_id)`,
  `create_shared_drive_permission()`, `update_shared_drive_permission()` i
  `delete_shared_drive_permission()` — kontrakt Shared Drives (capability
  `remote.shared_drives`). `list_shared_drives()` zwraca listę słowników z
  `id` i `name`; `create_shared_drive()`/`rename_shared_drive()` zwracają taki
  sam słownik, a `delete_shared_drive()` nie zwraca wartości. Operacje
  członków używają `RemotePermission` i tych samych opcjonalnych
  `expiration_time`/`remove_expiration` co uprawnienia plików, a
  `create_shared_drive_permission()` przyjmuje te same argumenty co
  `create_permission()` zamiast ścieżki. Domyślne implementacje zgłaszają
  `RemoteFileSystemError`; host udostępnia `SharedDrivesDialog`
  (`ui/shared_drives_dialog.py`) i okno członków oparte na
  `RemoteShareDialog`,
* `RemoteAccountInfo` oraz `RemoteFileSystem.account_info()` i
  `revoke_authorization()` — kontrakt informacji o koncie (nazwa, e-mail,
  identyfikator, opcjonalny limit i zużycie w bajtach) oraz odwołania tokenu
  OAuth. Domyślne implementacje zgłaszają `RemoteFileSystemError`. Sesja
  tworzy do tych wywołań tymczasowego providera i zamyka go w `finally`;
  `remove_saved_credential()` zwraca wynik z informacją, czy wpis usunięto,
  czy token odwołano i jaki błąd wystąpił,
* `RemoteRevision` oraz `RemoteFileSystem.list_revisions(path)`,
  `download_revision(path, revision_id, writable, progress, checkpoint)` i
  `restore_revision(path, revision_id, progress, checkpoint)` — kontrakt
  historii wersji pliku (capability `remote.versions`). `list_revisions()`
  zwraca wersje od najnowszej (`id`, `modified`, `modified_epoch`, `size`,
  `author`, `mime_type`, `keep_forever`), `download_revision()` strumieniuje
  zawartość wersji do obiektu z metodą `write(bytes)`, a
  `restore_revision()` ustawia ją jako bieżącą treść pliku. Domyślne
  implementacje zgłaszają `RemoteFileSystemError`;
* `RemoteFileSystem.search(path, options, checkpoint)` — opcjonalne
  wyszukiwanie po stronie providera (capability `remote.search`). `options`
  zawiera `file_name`, `case_sensitive`, `extensions`,
  `extension_case_sensitive`, `include_hidden` i `exclude_paths` (znormalizowane
  ścieżki absolutne tej samej sesji); provider zwraca listę wpisów plików, a
  host ponownie sprawdza ścieżkę pod katalogiem startowym, filtry nazwy,
  rozszerzenia, pliki ukryte i wykluczenia. Brak capability lub metody oznacza
  dotychczasowe iteracyjne skanowanie drzewa przez `listdir()`,
* `RemoteFileSystem.checksums(path, algorithms)` — opcjonalne sumy kontrolne z
  metadanych providera (capability `remote.checksum`). `algorithms` to lista
  żądanych algorytmów (`crc32`, `md5`, `sha1`, `sha256`), a `None` oznacza
  wszystkie dostępne; provider zwraca słownik tylko dla algorytmów, które
  potrafi podać bez pobierania pliku. Host strumieniuje plik wyłącznie po
  brakujące algorytmy i scala wyniki,
* `RemoteFileSystem.mkdir(path)`, `create_file(path)`, `remove(path, is_dir)`,
  `rename(old_path, new_path)`, `create_symlink(link_path, target_path)`,
  `set_permissions(path, mode)` i `set_ownership(path, owner, group)` —
  pojedyncze operacje mutujące używane przez menedżera transferów do
  tworzenia katalogów i podmiany pliku tymczasowego oraz przez menedżera
  operacji zdalnych do tworzenia pustego pliku, dowiązań, zmiany uprawnień
  oraz zmiany właściciela/grupy; starsze providery mogą ich nie
  implementować i wtedy zgłaszają `RemoteFileSystemError`. `create_file()`
  tworzy wyłącznie pusty plik; korzeń, kolizję nazwy i walidację ścieżki
  sprawdza menedżer operacji zdalnych. `set_permissions()` przyjmuje liczbowe
  bity uprawnień Uniksa do `0o7777` i nie korzysta z lokalnej bazy
  użytkowników. `set_ownership()` przyjmuje `owner` i/lub `group` (puste pole
  zostawia tę stronę bez zmian); SFTP wymaga numerycznych UID/GID, a
  FTP/FTPS przekazuje nazwę lub identyfikator w `SITE CHOWN`/`SITE CHGRP`.
  Provider nigdy nie rozwiązuje nazw przez lokalne `pwd`/`grp`,
* `RemoteFileSystem.home() -> str` — katalog startowy z profilu,
* `RemoteFileSystem.set_host_key_prompt(prompt)` — opcjonalne wywołanie
  instalowane przez `RemoteSessionManager` i przekazywane do providerów
  (również już otwartych sesji). `prompt` dostaje słownik z polami `host`
  (nazwa w formacie `known_hosts`: `host` dla portu 22 lub `[host]:port`),
  `hostname`, `port`, `key_type`, `key_data` i `fingerprint` (`SHA256:...`).
  Zwrócenie `True` ufa kluczowi dla tego połączenia i po udanym logowaniu
  zapisuje go w pliku QuickFile; `False` odrzuca połączenie przed wysłaniem
  poświadczeń. W GUI `HostKeyPrompt` (`ui/host_key_dialog.py`) przenosi
  wywołanie z wątku roboczego na wątek Qt i pokazuje `HostKeyDialog`,
* `RemoteFileSystem.set_certificate_prompt(prompt)` — opcjonalne wywołanie
  instalowane przez `RemoteSessionManager` i przekazywane do providerów
  (również już otwartych sesji). `prompt` dostaje słownik z polami `host`
  (`host` dla portu 21 lub `host:port`), `hostname`, `port`, `subject`,
  `issuer` i `fingerprint` (`SHA256:...`). Zwrócenie `True` ufa certyfikatowi
  dla tego połączenia i po udanym logowaniu zapisuje jego odcisk w pliku
  QuickFile; `False` odrzuca połączenie przed wysłaniem poświadczeń. W GUI
  `CertificatePrompt` (`ui/certificate_dialog.py`) przenosi wywołanie
  z wątku roboczego na wątek Qt i pokazuje `CertificateDialog`,
* `RemoteFileSystem.close()` — zwalnia połączenie i nie zgłasza błędu, gdy
  połączenie już zamknięto,
* `RemoteEntry` — `name`, `path`, `is_dir`, `size`, `modified`, `permissions`,
  `modified_epoch`, `is_symlink`, `link_target`, `is_broken_symlink`, `owner`,
  `group` i `mode`; pola są
  proste, więc przyszła wtyczka sandboxowana będzie mogła przesłać je przez
  IPC bez zmian. `owner` i `group` to nazwy lub identyfikatory liczbowe podane
  przez serwer (puste, gdy nieznane), a `mode` to liczbowe bity uprawnień
  (`0`, gdy nieznane). `modified` jest już sformatowany do wyświetlania
  (`YYYY-MM-DD HH:MM:SS`), a `modified_epoch` to ten sam czas jako sekundy od
  epoki (`0`, gdy nieznany), co pozwala zachować znaczniki czasu bez ponownego
  parsowania tekstu. `is_symlink` mówi hostowi, że wpis jest dowiązaniem
  symbolicznym (host nie podąża za katalogowymi dowiązaniami podczas
  transferów i usuwania), `link_target` niesie surowy cel podany przez serwer
  (pusty, gdy protokół go nie udostępnia), a `is_broken_symlink` oznacza cel,
  którego nie udało się rozwiązać. Uszkodzone dowiązanie ma `is_dir=False` i
  jest pomijane w rekurencyjnych transferach oraz odrzucane przy otwieraniu,
* `RemoteAuthenticationError` — złe dane logowania, odrzucony lub odrzucony
  przez użytkownika klucz hosta albo certyfikat FTPS; menedżer sesji zamyka
  wtedy połączenie, aby następne odświeżenie zapytało o poświadczenia
  ponownie,
* `RemoteTransferCancelled` — użytkownik anulował transfer; provider zamyka
  połączenie, bo przerwane polecenie może zostawić odpowiedź na wspólnym
  kanale sterującym.

## Zachowanie providera FTP/FTPS

`plugins/org.quickfile/ftp_filesystem/1.16.0/ftp_provider.py` używa
`ftplib` ze standardowej biblioteki Pythona.

* FTP: `ftplib.FTP`, FTPS: `ftplib.FTP_TLS` z `prot_p()` po zalogowaniu;
  domyślny kontekst `ssl.create_default_context()` weryfikuje certyfikat
  serwera wobec zaufanych CA systemu i nazwy hosta.
* **Weryfikacja certyfikatu FTPS.** Certyfikat prawidłowo podpisany przez
  zaufane CA systemu i zgodny z nazwą hosta jest akceptowany bez okna i bez
  wpisu w pliku QuickFile. Gdy weryfikacja się nie powiedzie (np. certyfikat
  self-signed, nieznane CA albo niezgodna nazwa hosta), provider odczytuje
  certyfikat i wywołuje callback `set_certificate_prompt()` z hostem,
  nazwą hosta, portem, `subject`, `issuer` i odciskiem `SHA256:...`.
  `CertificateDialog` pokazuje host, wystawcę i odcisk SHA-256 oraz przyciski
  `Trust`/`Cancel` (domyślny jest `Cancel`). Anulowanie okna albo brak
  callbacku kończy się `RemoteAuthenticationError` jeszcze przed wysłaniem
  `USER`/`PASS`. Po `Trust` odcisk jest przypinany również do połączeń
  danych, a certyfikat trafia atomowo do pliku
  `~/.config/QuickFile/known_certificates` (uprawnienia `0600`, katalog
  `0700`) dopiero po udanym zalogowaniu i `PROT P`; nieudane logowanie niczego
  nie zapisuje. Kolejne połączenia używają zapisanego odcisku bez okna, nadal
  sprawdzając certyfikat połączenia sterującego i danych. Zmieniony certyfikat
  jest odrzucany jako `RemoteAuthenticationError` bez okna, bez wysłania
  poświadczeń i bez nadpisywania pliku zaufanych certyfikatów.
* **Sprawdzanie unieważnienia certyfikatu FTPS (CRL/OCSP).** Po zaakceptowaniu
  certyfikatu (przez systemowe CA, zapisany odcisk albo `Trust`) i przed
  wysłaniem `USER`/`PASS` provider sprawdza unieważnienie przez
  `app/remote/revocation.py`. Certyfikat jest analizowany pod kątem rozszerzeń
  `AuthorityInformationAccess` (OCSP i `caIssuers`) oraz
  `CRLDistributionPoints`; pobierane są wyłącznie adresy `http`/`https` bez
  danych uwierzytelniających, z limitem 5 s na żądanie, łącznym limitem 8 s,
  maksymalnie 3 adresami każdego typu i limitem rozmiaru odpowiedzi
  (256 KiB dla certyfikatu/OCSP, 2 MiB dla CRL). Przekierowania poza
  `http`/`https` są odrzucane. Certyfikat wystawcy jest pobierany z `caIssuers`
  (DER, PEM lub PKCS#7) i weryfikowany podpisem certyfikatu serwera; dla
  certyfikatu self-signed wystawcą jest on sam. Najpierw wysyłane jest żądanie
  OCSP (`POST`); odpowiedź musi być podpisana przez wystawcę albo certyfikat
  respondera wystawiony przez wystawcę z rozszerzeniem `OCSP Signing`, mieć
  zgodny numer seryjny, świeży zakres `thisUpdate`/`nextUpdate` i status.
  Gdy OCSP jest niedostępne lub zwróciło nieznany status, sprawdzany jest
  CRL podpisany kluczem wystawcy z pasującą nazwą wystawcy i świeżym
  `nextUpdate`. Status `revoked` z ważnej odpowiedzi OCSP albo CRL kończy się
  `RemoteAuthenticationError` przed wysłaniem poświadczeń i — w ścieżce
  `Trust` — bez zapisu odcisku w `known_certificates`. Brak punktów
  unieważnienia, błąd pobrania, nieaktualna lub błędnie podpisana odpowiedź
  dają wynik `unknown`: provider loguje ostrzeżenie (albo `debug` przy braku
  punktów) i kontynuuje połączenie (polityka soft-fail).
* **Zarządzanie zaufanymi certyfikatami FTPS.**
  `Options → Manage FTPS Certificates...` otwiera `KnownCertificatesDialog`,
  który czyta plik `~/.config/QuickFile/known_certificates`
  (`app/remote/known_certificates.py`) i pokazuje host oraz odcisk
  `SHA256:...`. Zaznaczony wpis można usunąć po potwierdzeniu; następne
  połączenie ponownie poprosi o zaufanie certyfikatowi. Certyfikaty zaufane
  systemowym CA nie są zapisywane w tym pliku.
* Najpierw `MLSD` z faktami `type`, `size`, `modify`, `perm`, `unix.mode`,
  `unix.uid` i `unix.gid`; z nich provider wypełnia `permissions`, `owner`,
  `group` i `mode` (gdy serwer nie poda `unix.mode`, `permissions` zostaje
  surowy fakt `perm`, a `mode` wynosi `0`).
* Gdy serwer odpowie `500`, `501`, `502` lub `504`, provider przechodzi na
  `LIST` i parsuje format uniksowy, zachowując właściciela, grupę oraz
  uprawnienia zamienione na `mode`. Wpisy `total ...` i nieznane formaty są
  pomijane.
* Zmiana uprawnień wysyła `SITE CHMOD <mode> <path>` z czterocyfrową wartością
  ósemkową; odpowiedzi `500`, `502` i `504` dają `RemoteFileSystemError`
  o braku wsparcia `SITE CHMOD`, a znaki nowej linii w ścieżce są odrzucane
  przed wysłaniem polecenia.
* Zmiana właściciela/grupy wysyła `SITE CHOWN <owner> <path>` i/lub
  `SITE CHGRP <group> <path>` (tylko niepuste strony). Odpowiedzi `500`, `502`
  i `504` dla danej komendy dają `RemoteFileSystemError` o jej braku wsparcia,
  a argumenty ze spacjami, znakami sterującymi lub nowej linii są odrzucane
  przed wysłaniem polecenia.
* Dowiązania symboliczne są rozpoznawane w `MLSD` po typie
  `OS.unix=slink...`/`OS.unix=symlink`/`link` z celem po dwukropku, a w
  fallbacku `LIST` po początkowym znaku `l` i rozdzieleniu `nazwa -> cel`.
  Provider FTP/FTPS nie rozwiązuje celu, więc wpis ma `is_symlink=True`,
  `link_target` z surowym celem, `is_broken_symlink=False` i `is_dir=False`
  nawet dla dowiązania do katalogu.
* Tworzenie dowiązania używa `SITE SYMLINK <target> <link>` (kolejność celu i
  linku wymagana przez ProFTPD `mod_site_misc`). Odpowiedź `500`, `502` lub
  `504` jest mapowana na `RemoteFileSystemError` z komunikatem o braku
  wsparcia symbolicznych dowiązań; argumenty zawierające `\r` lub `\n` są
  odrzucane przed wysłaniem polecenia.
* Połączenie jest nawiązywane leniwie przy pierwszym `listdir()`, z limitem
  czasu 20 s; tryb pasywny jest włączony jawnie.
* Błąd logowania `530` jest mapowany na `RemoteAuthenticationError`, pozostałe
  błędy połączenia na `RemoteFileSystemError` z czytelnym komunikatem.
* Gdy połączenie zerwie się w trakcie listowania, provider zamyka klienta, więc
  następne odświeżenie łączy się ponownie zamiast wielokrotnie używać martwego
  gniazda.
* `listdir`, transfery i mutacje współdzielą jedną blokadę `RLock`. Dzięki temu
  odświeżenie panelu nie wplata poleceń FTP w środek wysyłania lub pobierania
  pliku na tym samym kanale sterującym.
* Pobieranie używa `RETR` i strumieniuje fragmenty przez `retrbinary`.
  Wysyłanie używa `STOR` i opakowuje plik w czytnik, który przed każdym
  fragmentem sprawdza anulowanie i pauzę. `offset > 0` wysyła polecenie
  `REST <offset>` przed `RETR`/`STOR` i odpowiednio ustawia pozycję pliku
  lokalnego (dopisanie przy pobieraniu, `seek` przy wysyłaniu).
  `download_stream()` i `upload_stream()` przenoszą te same fragmenty przez
  obiekt file-like bez tworzenia pliku lokalnego. `copy_file()` w obrębie
  jednego połączenia otwiera drugie połączenie FTP/FTPS do odczytu źródła
  i strumieniuje je ograniczonym buforem `StreamPipe` do `STOR` na połączeniu
  głównym; dzięki temu jeden kanał sterujący nie wykonuje jednocześnie `RETR`
  i `STOR`.
* Czas modyfikacji jest odczytywany z faktu `modify` (UTC wg RFC 3659) jako
  `modified_epoch`. `set_modified_time()` wysyła `MFMT YYYYMMDDHHMMSS`
  (UTC); gdy serwer odpowie błędem `5xx`, brak wsparcia jest logowany na
  poziomie `debug` i transfer nadal się kończy sukcesem.
* `MKD`, `DELE`, `RMD` i `RNFR`/`RNTO` są dostępne w providerze. Korzysta z
  nich zarówno menedżer transferów (tworzenie brakujących katalogów i podmiana
  pliku tymczasowego), jak i menedżer operacji zdalnych (nowy katalog, zmiana
  nazwy, usuwanie). `create_file()` wysyła `STOR` z pustym strumieniem
  (`io.BytesIO(b"")`) i odrzuca pustą ścieżkę lub znak nowej linii przed
  połączeniem; kolizję nazwy sprawdza wcześniej menedżer operacji zdalnych.
* Anulowanie transferu zamyka klienta (`_reset_client`), ponieważ po przerwanym
  `RETR`/`STOR` na kanale sterującym może pozostać nieodebrana odpowiedź.
  Następna operacja łączy się ponownie i używa hasła trzymanego w pamięci.

## Zachowanie providera SFTP

`plugins/org.quickfile/ftp_filesystem/1.16.0/sftp_provider.py` używa `paramiko`
do połączenia SSH i sesji SFTP. `FtpFileSystemPlugin.create_filesystem()`
wybiera ten provider, gdy profil ma protokół `sftp`; dla `ftp` i `ftps`
pozostaje `FtpFileSystem`.

* Połączenie jest nawiązywane leniwie przy pierwszym `listdir()`, z limitem
  czasu 20 s (`timeout`, `banner_timeout` i `auth_timeout`). Kolejność
  uwierzytelniania: jawny `private_key` z profilu → agent SSH (`use_agent`) →
  pierwszy istniejący `IdentityFile` z `~/.ssh/config` (`use_ssh_config`) →
  hasło. `look_for_keys=False` zawsze wyłącza automatyczne wyszukiwanie kluczy
  w `~/.ssh`; `allow_agent=True` jest włączane wyłącznie przez `use_agent`.
* **Konfiguracja `~/.ssh/config`.** Dla profilu z `use_ssh_config` provider
  rozwiązuje przez `app/remote/ssh_config.py` opcje `HostName`, `User`, `Port`,
  `IdentityFile`, `ProxyJump` i `ProxyCommand`. `HostName` zastępuje alias z
  profilu, niepusta nazwa użytkownika z profilu ma pierwszeństwo przed `User`,
  a port inny niż domyślny (22) przed `Port`. Z wielu `IdentityFile` używany
  jest pierwszy istniejący plik; jawny `private_key` zawsze wygrywa, a przy
  `use_agent` pliki z configu są pomijane. Błąd składni, nieprawidłowy port lub
  nieprawidłowy `ProxyJump` kończą się `SshConfigError` (provider zgłasza
  `RemoteFileSystemError`) przed próbą połączenia. Brak pliku configu oznacza
  pozostawienie wartości z profilu.
* **`ProxyJump`.** Łańcuch hostów pośrednich jest rozdzielany przecinkami;
  każdy wpis ma postać `[user@]host[:port]` (IPv6 w nawiasach) albo
  `ssh://[user@]host[:port]/` bez hasła, zapytania i fragmentu. `none` wyłącza
  proxy. Dla każdego hosta pośredniego rozwiązywane są jego własne `HostName`,
  `User`, `Port` i `IdentityFile`; zagnieżdżone `ProxyJump` i `ProxyCommand` w
  bloku hosta pośredniego nie są rozwijane. Tokeny `%%`, `%h`, `%n`, `%p` i
  `%r` są rozwijane przed parsowaniem listy. Połączenia powstają przez kanały
  `direct-tcpip` kolejnych połączeń SSH, a klucze hostów pośrednich podlegają
  tej samej weryfikacji i oknie `HostKeyDialog` co serwer docelowy. Host
  pośredni loguje się kluczem z agenta SSH, gdy profil ma `use_agent`, w
  przeciwnym razie pierwszym istniejącym `IdentityFile` (z frazą hasła z
  sesji, jeśli klucz jest zaszyfrowany); hasło profilu nigdy nie jest
  wysyłane do hosta pośredniego. Nowe klucze hostów pośrednich są zapisywane
  dopiero po udanym połączeniu z serwerem docelowym. Zamknięcie sesji zamyka
  kanały i połączenia wszystkich hostów pośrednich.
* **`ProxyCommand`.** Gdy skonfigurowano `ProxyCommand`, provider rozwija
  tokeny `%%`, `%h`, `%n`, `%p` i `%r` i uruchamia polecenie lokalnie przez
  powłokę (`paramiko.ProxyCommand` na Windows) jako gniazdo połączenia SSH.
  Polecenie może pochodzić z `~/.ssh/config`; nie jest uruchamiane, gdy
  aktywny jest `ProxyJump`. Błąd uruchomienia lub zamknięcie procesu przed
  negocjacją kończy się `RemoteFileSystemError`; proces jest zamykany razem z
  sesją. Gdy w bloku są oba dyrektywy, wygrywa pierwsza w kolejności configu;
  `none` wyłącza daną dyrektywę.
* **Agent SSH.** Gdy profil ma `use_agent`, provider sprawdza
  `paramiko.Agent().get_keys()` i zamyka sondę; pusty agent kończy się
  `RemoteAuthenticationError` jeszcze przed nawiązaniem połączenia i bez
  pytania o hasło. Połączenie używa `allow_agent=True`, `look_for_keys=False`
  i `password=None`, więc odrzucony klucz agenta nie powoduje fallbacku do
  hasła.
* **Logowanie kluczem SSH.** Gdy profil ma `private_key` albo config wskazuje
  istniejący `IdentityFile`, provider ładuje klucz przez
  `paramiko.PKey.from_path` (RSA, ECDSA, Ed25519, DSS) i łączy się metodą
  `publickey` (`pkey=`, bez hasła). Klucz niezaszyfrowany działa bez sekretu
  (`""`); klucz zaszyfrowany wymaga frazy hasła z sesji lub magazynu.
  Brak frazy albo błędna fraza kończą się `RemoteAuthenticationError` jeszcze
  przed wysłaniem czegokolwiek do serwera, więc panel może ponownie o nią
  zapytać. Brakujący, nieczytelny lub uszkodzony jawny plik klucza to
  `RemoteFileSystemError`, bez próby połączenia; brakujący `IdentityFile` z
  configu jest pomijany (sprawdzany jest kolejny albo hasło). Ścieżka klucza
  jest rozwinięta względem katalogu domowego (`~`).
* **Weryfikacja klucza hosta (TOFU z potwierdzeniem).** Klucze są sprawdzane
  wobec systemowego `~/.ssh/known_hosts` (tylko do odczytu) oraz wobec pliku
  `~/.config/QuickFile/known_hosts`; nazwa i port pochodzą z połączenia po
  zastosowaniu `~/.ssh/config`, nie z aliasu w profilu. Nieznany klucz hosta
  nie jest zaufany automatycznie: provider wywołuje zainstalowane przez host
  wywołanie
  `set_host_key_prompt(callback)` z hostem, typem klucza i odciskiem
  `SHA256:...`, a GUI otwiera modalne okno `HostKeyDialog` z przyciskami
  `Trust`/`Cancel` (domyślny jest `Cancel`). Zaufanie kluczowi dodaje go do
  pamięci połączenia i zapisuje atomowo w pliku QuickFile z uprawnieniami
  `0600` (katalog `0700`, gdy trzeba go utworzyć), ale dopiero po udanym
  uwierzytelnieniu. Anulowanie okna albo brak callbacku kończy się
  `RemoteAuthenticationError` jeszcze przed wysłaniem poświadczeń. Zmieniony
  klucz jest odrzucany jako `RemoteAuthenticationError` bez okna i bez
  nadpisywania `known_hosts`. Nieudane logowanie nie zapisuje nowego klucza.
* **Zarządzanie zaufanymi kluczami hostów.** `Options → Manage SSH Host Keys...`
  otwiera `KnownHostsDialog`, który czyta plik QuickFile (`app/remote/known_hosts.py`)
  i pokazuje host, typ klucza, odcisk `SHA256:...` oraz komentarz. Offset
  `@revoked`/`@cert-authority` i hosty zahaszowane są wyświetlane bez zmian.
  Zaznaczony wpis można usunąć po potwierdzeniu; plik jest przepisywany
  atomowo z `0600`, a pozostałe wpisy i komentarze zostają nietknięte.
  Systemowy `~/.ssh/known_hosts` pozostaje tylko do odczytu i trzeba go
  edytować ręcznie. Po usunięciu wpisu następne połączenie ponownie poprosi
  w oknie `HostKeyDialog`, czy zaufać kluczowi hosta.
* `listdir()` korzysta z `listdir_attr()`: zwraca rozmiar, katalogi z bitów
  `st_mode`, czas modyfikacji w formacie `YYYY-MM-DD HH:MM:SS`,
  symboliczne uprawnienia (9 znaków), `owner`/`group` jako liczbowe
  identyfikatory `st_uid`/`st_gid` oraz `mode` z bitów uprawnień. Nazwy `.`/`..`
  oraz zawierające `/` lub `\` są pomijane, tak jak w providerze FTP.
* Dowiązania symboliczne (`stat.S_ISLNK`) są rozpoznawane po `st_mode` z
  `listdir_attr()`; provider czyta cel przez `readlink()` w trybie
  najlepszej próby (brak wsparcia zostawia pusty `link_target`) i rozwiązuje
  go przez `stat()`, żeby ustawić `is_dir` oraz rozmiar i czas celu
  (uprawnienia, `owner`, `group` i `mode` nadal pochodzą z `lstat` linku).
  Cel, którego nie da się rozwiązać
  (brakujący, pętla, poza dostępnym katalogiem lub odrzucony przez serwer),
  ustawia `is_broken_symlink=True` i pozostawia wpis jako plik (`is_dir=False`)
  z metadanymi z `lstat`. Bezpośredni odczyt pliku spod ścieżki dowiązania
  podąża za celem, ale menedżer transferów zachowuje link przez
  `create_symlink(target, link)` zamiast kopiować treść celu, a usunięcie
  dowiązania usuwa sam link.
* Pobieranie i wysyłanie strumieniują pliki fragmentami po 32 KiB, wywołując
  `checkpoint()` przed każdym fragmentem oraz `progress(len(chunk))` po jego
  zapisaniu lub wysłaniu. Anulowanie (`RemoteTransferCancelled`) albo błąd
  operacji zamyka sesję SFTP i połączenie SSH, więc następna operacja łączy
  się ponownie i używa hasła z pamięci. `offset > 0` ustawia `seek(offset)` na
  strumieniu zdalnym i lokalnym (pobieranie dopisuje lokalnie, wysyłanie
  otwiera plik zdalny w trybie `r+b`). `set_modified_time()` wywołuje
  `sftp.utime()`. `listdir()` wypełnia `modified_epoch` bezpośrednio z
  `st_mtime`. `download_stream()`, `upload_stream()` i `copy_file()`
  działają na uchwytach SFTP bez plików lokalnych; `copy_file()` otwiera
  uchwyt źródłowy i docelowy na tej samej sesji i przepisuje fragmenty
  naprzemiennie, z `seek(offset)` przy wznawianiu.
* `mkdir()`, `create_file()`, `remove()` (`remove` dla pliku, `rmdir` dla
  katalogu), `rename()`, `create_symlink()`, `set_permissions()` i
  `set_ownership()` są mapowane odpowiednio na `mkdir`, `open(path, "wx")`
  z natychmiastowym zamknięciem uchwytu (`O_CREAT|O_EXCL` tworzy pusty plik
  wyłącznie, gdy nie istnieje), `remove`/`rmdir`, `rename`,
  `symlink(target, link)`, `chmod(path, mode)` oraz `chown(path, uid, gid)`
  w SFTP (Paramiko tworzy dowiązanie pod `link`, wskazujące `target`).
  `create_file()` odrzuca pustą ścieżkę i znak nowej linii przed połączeniem.
  Dla `set_ownership()` ze zmianą tylko jednej strony provider odczytuje
  bieżące `st_uid`/`st_gid` przez `stat()`, ponieważ `chown()` zawsze wysyła
  oba identyfikatory; wymagane są numeryczne identyfikatory z zakresu
  `0..0xFFFFFFFF`. Korzystają z nich menedżer transferów i menedżer operacji
  zdalnych.
* `listdir`, transfery i mutacje współdzielą tę samą blokadę `RLock` co
  provider FTP, więc odświeżenie panelu nie przerywa transferu.

## Transfery między panelami

`DialogHandler.copy_selected_item()` i `move_selected_item()` rozpoznają
cztery przypadki:

| Źródło | Cel | Zachowanie |
|---|---|---|
| lokalne | lokalne | dotychczasowe okno kopiowania/przenoszenia i lokalna wtyczka |
| zdalne | lokalne | pobieranie przez `RemoteTransferManager` |
| lokalne | zdalne | wysyłanie przez `RemoteTransferManager` |
| zdalne | zdalne | kopiowanie/przenoszenie strumieniowe przez `RemoteTransferManager` |

Mieszanka elementów lokalnych i zdalnych w jednym zaznaczeniu jest odrzucana.
Przed startem transferu panel zdalny wywołuje `ensure_session()`, więc brak
hasła jest uzupełniany synchronicznie, jeszcze przed pokazaniem okna. Dla
transferu zdalne→zdalne sprawdzane są oba panele (źródła i celu).

Okno `RemoteTransferDialog` dziedziczy po `CopyDialog`, dzięki czemu działa ten
sam wybór nadpisywania, zachowania znacznika czasu (`preserve_timestamp`,
domyślnie włączony), limit prędkości, pasek postępu, pauza i anulowanie.
Różnice to `TaskType.REMOTE_TRANSFER`, brak `plugin_id` oraz opcja
`direction` (`download`/`upload`/`remote`). Dla kopiowania zdalne→zdalne
tytuł to „Remote Copy” i akcja `remote_copy`; dla przenoszenia dochodzi
`move=True`, a tytuł okna i nazwa akcji zmieniają się na „Move”/`remote_move`.

Menedżer transferu (`app/remote/transfer.py`) działa w wątku puli zadań:

1. Planuje całe drzewo przed zapisem: wykrywa kolizje, respektuje
   `overwrite` i tworzy listę plików oraz brakujących katalogów. Każdy plik
   niesie `modified_epoch` — czas zdalny z `RemoteEntry` (pobieranie,
   kopiowanie zdalne) albo czas lokalny źródła (wysyłanie). Dla
   zdalne→zdalne plan odrzuca skopiowanie lub przeniesienie katalogu do
   niego samego albo do potomka na tym samym połączeniu oraz przeniesienie
   zdalnego korzenia `/`; plik kopiowany na siebie jest pomijany, a pominięte
   kolizje nie trafiają do listy usuwanych źródeł. Dowiązania symboliczne są
   przenoszone, kopiowane i wysyłane jako same dowiązania: ich cel nie jest
   odczytywany ani kopiowany, a surowy cel z lokalnego `readlink` albo
   zdalnego `link_target` zostaje zapisany w nowym linku (dla pobierania
   lokalne `os.symlink`, dla wysyłania i kopiowania zdalnego
   `provider.create_symlink`). Dowiązanie zdalne bez podanego przez serwer
   celu jest pomijane z ostrzeżeniem, bo nie da się go wiernie odtworzyć.
   Plan wysyłania i kopiowania zdalnego odmawia utworzenia plików przez
   istniejące zdalne dowiązanie katalogowe (`A remote symbolic link already
   uses the name '{name}'.`), a kolizja z istniejącym dowiązaniem jest
   pomijana bez `overwrite` albo zastępowana nowym dowiązaniem.
2. Tworzy katalogi lokalne przez `os.makedirs` albo zdalne przez `MKD`
   (SFTP `mkdir`).
3. Pobiera plik do ukrytego, stałego pliku częściowego `.nazwa.qfpart`
   w katalogu docelowym i podmienia go przez `os.replace`, więc przerwany
   transfer nie zostawia częściowego pliku pod docelową nazwą. Gdy plik
   częściowy istnieje i jest mniejszy od źródła, pobieranie wznawia się od
   jego rozmiaru (`offset` + `REST`/`seek`), a pasek postępu uwzględnia już
   pobrane bajty. Plik częściowy równy lub większy od źródła jest
   odrzucany i transfer startuje od początku.
4. Wysyła plik pod zdalną nazwę `nazwa.qfpart`, usuwa stary plik docelowy
   (gdy nadpisanie jest włączone) i wykonuje `RNFR`/`RNTO` (SFTP `rename`).
   Katalogi zdalne są zakładane przed plikami. Jeśli zdalny plik częściowy
   istnieje i jest mniejszy od źródła, wysyłanie wznawia się od jego rozmiaru;
   gdy katalog zajmuje nazwę pliku częściowego, zadanie kończy się błędem.
   Istniejący zdalny plik częściowy będący dowiązaniem symbolicznym jest
   najpierw usuwany, żeby wznowienie nigdy nie zapisywało przez link.
   Dla providerów z capability `remote.resumable_upload` menedżer zapisuje
   `RemoteUploadSession` (URI sesji, potwierdzony offset i metadane) oraz
   rekord zadania w `~/.config/QuickFile/remote_uploads.json` — atomowo, z
   uprawnieniami `0600`, bez sekretów i poza `settings.json`. Po restarcie
   `TaskQueueManager.restore_remote_transfers()` odtwarza przerwane zadania
   jako wstrzymane z tym samym identyfikatorem i wznawia je automatycznie po
   otwarciu wymaganej sesji; stan jest usuwany po udanym uploadzie, końcu
   zadania i anulowaniu. Kopiowanie zdalne→zdalne używa tej samej nazwy
   `nazwa.qfpart` i tego samego wznowienia: przy tym samym obiekcie providera
   wywołuje
   `copy_file()`, a między różnymi profilami uruchamia `download_stream()`
   źródła i `upload_stream()` celu równolegle przez ograniczony w pamięci
   `StreamPipe` (`app/remote/streaming.py`). Plik nigdy nie jest zapisywany
   na dysku lokalnym; przy błędzie źródła wyjątek źródła trafia do zadania,
   a wątek zapisujący jest przerywany. Limit prędkości, pauza i anulowanie
   działają przez `checkpoint()` i postęp liczonego zapisu celu.
5. Po udanym transferze, gdy `preserve_timestamp` jest włączone, ustawia czas
   modyfikacji: lokalny przez `os.utime` po pobraniu oraz zdalny przez
   `set_modified_time()` po wysłaniu. Błąd ustawienia czasu zdalnego jest
   logowany jako ostrzeżenie i nie przerywa transferu.
6. Raportuje postęp jako `(bieżący, ogólny, prędkość)`; prędkość liczy tylko
   faktycznie przesłane bajty, bez wznowionego prefiksu. Po zakończeniu oba
   panele są odświeżane.

Anulowanie lub błąd transferu zostawia plik `.qfpart` z już przesłanymi
bajtami, żeby kolejne uruchomienie mogło go wznowić. Pusty plik częściowy
(utworzony, zanim cokolwiek zapisano) jest usuwany. Wznowienie opiera się na
rozmiarze pliku częściowego i nie porównuje sum kontrolnych ani czasu
modyfikacji, więc nadpisany plik źródłowy o tej samej długości może wymagać
ręcznego usunięcia `.qfpart`. Nieudany transfer z zerową liczbą bajtów nadal
sprząta plik tymczasowy.

Kolizje nazw katalogu i pliku są błędem planowania zamiast cichego nadpisania.
Niebezpieczne nazwy zwrócone przez serwer (`.`/`..`, ukośnik lub backslash) są
pomijane zarówno przy `MLSD`, jak i przy fallbacku `LIST`, żeby nie mogły
wybrać ścieżki poza katalogiem docelowym.

## Przenoszenie między panelami

F6/menu Przenieś używa tej samej ścieżki co kopiowanie, ale zadanie dostaje
`move=True`. Menedżer najpierw wykonuje cały transfer, a źródło usuwa dopiero
po jego sukcesie:

* Usuwane są wyłącznie pliki faktycznie skopiowane. Plik pominięty przy
  kolizji zostaje na miejscu, a jego katalog nie znika, bo `RMD`/`rmdir`
  (SFTP `rmdir`) nie usuwa niepustego katalogu.
* Katalogi źródłowe są próbowane od najgłębszych. Błąd usunięcia katalogu jest
  logowany, bo zwykle oznacza pominięty plik; błąd usunięcia pliku kończy
  zadanie komunikatem, choć kopie już istnieją.
* Nie można przenieść zdalnego korzenia `/` ani lokalnego korzenia systemu
  plików — to zabezpieczenie przed skasowaniem całego drzewa po kopiowaniu.
* Anulowanie w trakcie sprzątania zostawia część źródeł, ale wszystkie kopie
  są już kompletne. Przenoszenie działa również między dwiema lokalizacjami
  zdalnymi (także między różnymi profilami): źródła są usuwane dopiero po
  skopiowaniu wszystkich plików, a pominięte kolizje i ich katalogi zostają
  na miejscu.

## Operacje zdalne

Tworzenie pliku, katalogu, dowiązania symbolicznego, zmiana nazwy, zmiana
uprawnień, pomiar rozmiaru katalogu, wyszukiwanie plików i usuwanie są dostępne
z tych samych menu i skrótów co dla plików lokalnych.
`DialogHandler` rozpoznaje ścieżkę zdalną i zamiast `FileManager` kolejkuje
zadanie `TaskType.REMOTE_OPERATION`; lokalna ścieżka nadal trafia do
dotychczasowego kodu.

* **Nowy plik** — `New File` (`Shift+F4`) w panelu zdalnym pyta o nazwę
  (`File name:`), przycina białe znaki i odrzuca pustą nazwę, `.`, `..` oraz
  nazwy z `/` lub `\` komunikatem `DialogHandler`/`Invalid Name`.
  `DialogHandler._create_remote_file()` buduje adres w bieżącym katalogu
  przez `_remote_child_url()`, zapisuje akcję `create_file` w logu i kolejkuje
  zadanie `create_file` po `ensure_session()`. `RemoteOperationManager`
  sprawdza poprawność adresu, odmawia zmiany korzenia (`/`) i kolizji z
  istniejącym wpisem (`_entry()`), po czym wywołuje
  `provider.create_file(path)` i zwraca
  `{"action": "create_file", "path": "<adres>"}`. Provider FTP/FTPS wysyła
  pusty `STOR`, a SFTP otwiera plik w trybie `wx` (`O_EXCL`).
* **Nowy katalog** — `MKD` (SFTP `mkdir`) w bieżącym katalogu panelu; nazwa
  nie może być pusta, nie może zawierać `/` ani `\`.
* **Utwórz dowiązanie** — `ApplicationLogicHandler.create_link()` wybiera
  zaznaczony element jako cel i katalog nieaktywnego panelu (albo aktywnego,
  gdy nieaktywny nie istnieje) jako miejsce utworzenia linku. Oba adresy muszą
  należeć do tego samego połączenia; mieszanie lokalizacji lokalnej i zdalnej
  lub dwóch profili jest odrzucane komunikatem. `DialogHandler` pyta o nazwę
  linku (domyślnie nazwę celu), a `RemoteOperationManager` sprawdza korzeń,
  istnienie katalogu nadrzędnego, brak kolizji nazwy i istnienie celu, po czym
  zapisuje cel względem katalogu linku (`posixpath.relpath`) i wywołuje
  `provider.create_symlink(link_path, target_path)`. Provider SFTP używa
  `sftp.symlink(target, link)`; provider FTP/FTPS wysyła
  `SITE SYMLINK <target> <link>` (składnia ProFTPD `mod_site_misc`) i przy
  odpowiedzi `500`/`502`/`504` zgłasza czytelny błąd o braku wsparcia serwera.
  Argumenty z `\r`/`\n` są odrzucane przed wysłaniem polecenia.
* **Zmień nazwę** — `RNFR`/`RNTO` (SFTP `rename`) w tym samym katalogu i na
  tym samym połączeniu; nazwa docelowa nie może już istnieć.
* **Zmień uprawnienia** — akcja `operations.change_permissions`
  (`ApplicationLogicHandler.change_permissions()`) dla ścieżki zdalnej otwiera
  `RemotePermissionsDialog` z bieżącym trybem i uprawnieniami wpisu. Dialog
  przyjmuje 1–4 cyfry ósemkowe (z opcjonalnym `0o` lub wiodącym zerem) w
  zakresie `0..0o7777` i odrzuca nieprawidłowy tekst przed zamknięciem.
  `DialogHandler.set_remote_permissions()` sprawdza korzeń, istnienie wpisu
  i błędy listowania, a `RemoteOperationManager` wykonuje akcję
  `set_permissions` z walidacją trybu i wywołuje
  `provider.set_permissions(path, mode)`. Dla ścieżki lokalnej akcja tylko
  informuje, że zmiana uprawnień jest obsługiwana wyłącznie dla plików
  zdalnych; lokalny edytor atrybutów (`change_owner()` dla ścieżki lokalnej)
  nadal korzysta z lokalnych `pwd`/`grp` i nie jest używany dla paneli
  zdalnych.
* **Zmień właściciela i grupę** — akcja `operations.change_owner`
  (`ApplicationLogicHandler.change_owner()`) dla ścieżki zdalnej otwiera
  `RemoteOwnershipDialog` z bieżącym właścicielem i grupą wpisu. Puste pole
  zostawia tę stronę bez zmian, oba puste są odrzucane, a dla SFTP dialog
  wymaga numerycznych identyfikatorów `0..0xFFFFFFFF`; nazwy z białą spacją
  lub znakami sterującymi są odrzucane przed wysłaniem. Dialog zwraca tylko
  strony faktycznie zmienione względem wpisu, więc `DialogHandler`
  `set_remote_ownership()` nie kolejkuje zadania, gdy nic się nie zmieniło.
  Sprawdza korzeń, istnienie wpisu i błędy listowania, a
  `RemoteOperationManager` wykonuje akcję `set_ownership` z walidacją wartości
  i wywołuje `provider.set_ownership(path, owner, group)`. Adresy zdalne
  nigdy nie trafiają do lokalnych `pwd`/`grp` ani `os.chown`.
* **Udostępnianie (Google Drive)** — akcja `operations.share` (`Share...`) w
  menu `Operations` wywołuje `ApplicationLogicHandler.share_selected_item()`.
  Dla ścieżki zdalnej `DialogHandler.set_remote_sharing()` sprawdza korzeń,
  istnienie wpisu i otwartą sesję, a następnie otwiera
  `RemoteShareDialog` (`ui/remote_share_dialog.py`) z providerem sesji.
  Dialog wyświetla tabelę uprawnień z rolą, odbiorcą, wygaśnięciem i dostępem
  (bezpośredni lub dziedziczony z Drive) i pozwala dodać użytkownika, grupę,
  domenę lub udostępnienie linkiem, ustawić wygaśnięcie dla użytkownika/grupy,
  zmienić rolę (`reader`/`commenter`/`writer`/`owner`), zmienić lub usunąć
  wygaśnięcie (`RemoteExpirationDialog`), przenieść własność po
  potwierdzeniu i usunąć uprawnienie po potwierdzeniu; uprawnienia
  dziedziczone są tylko do odczytu. Pole `Sharing link:` i przycisk
  `Copy Link` pobierają link przez `get_share_link()`, wyświetlają go i
  kopiują do schowka. Metody
  `RemoteFileSystem.list_permissions()`/`create_permission()`/
  `update_permission()`/`delete_permission()`/`transfer_ownership()` domyślnie
  kończą się błędem odpowiednio „This remote file system does not support
  sharing.” i „This remote file system does not support transferring
  ownership.”, a `get_share_link()` błędem „This remote file system does not
  support sharing links.”; implementuje je provider Google Drive (Drive
  permissions API i `webViewLink`). Dla ścieżki lokalnej akcja informuje, że
  udostępnianie jest obsługiwane tylko dla plików zdalnych.
* **Zarządzanie Shared Drives (Google Drive)** — przycisk `Manage Shared
  Drives...` w dialogu połączenia (widoczny tylko dla Google Drive) tworzy
  tymczasowy filesystem przez `configured_plugin()`/`create_filesystem()`,
  weryfikuje capability `remote.shared_drives` i otwiera `SharedDrivesDialog`
  (`ui/shared_drives_dialog.py`), zamykając provider w `finally`. Dialog
  listuje Shared Drives, tworzy nowy, zmienia nazwę, usuwa po potwierdzeniu i
  otwiera okno członków (`RemoteShareDialog` z `drive_id`/`drive_name`), które
  korzysta z endpointów `*_shared_drive_permission()` i ról
  `reader`/`commenter`/`writer`/`organizer`/`fileorganizer`. Metody
  Shared Drives domyślnie kończą się błędem „This remote file system does not
  support Shared Drives.” lub „This remote file system does not support Shared
  Drive permissions.”; wtyczka Google Drive deklaruje capability
  `remote.shared_drives`.
* **Właściwości** — `show_properties_dialog()` dla ścieżki zdalnej buduje
  dane z `RemoteEntry` (rozmiar, data modyfikacji, uprawnienia, właściciel,
  grupa i cel dowiązania), bez lokalnego `os.stat`, `pwd` ani `grp`. Dla
  korzenia zdalnego pokazuje wyłącznie pełną ścieżkę; błąd listowania trafia
  do pola błędu okna właściwości.
* **Rozmiar katalogu** — `ApplicationLogicHandler.calculate_directory_size()`
  dla ścieżki zdalnej kolejkuje `TaskType.REMOTE_OPERATION` z akcją
  `directory_size` zamiast lokalnego `TaskType.CALCULATE_SIZE`.
  `RemoteOperationManager._directory_size()` sprawdza istnienie wpisu i typ
  katalogu dla ścieżki innej niż `/` (korzeń może być skanowany, bo operacja
  tylko czyta), a następnie iteracyjnie przegląda drzewo przez
  `provider.listdir()`. Dowiązania symboliczne są pomijane bez podążania za
  celem, a do sumy trafiają wyłącznie rozmiary plików (`entry.size or 0`).
  Przed każdym katalogiem i wpisem wywoływany jest `_checkpoint(task_context)`
  (pauza i anulowanie), a `task.set_details(directory)` pokazuje bieżąco
  skanowany katalog. Wynik `{"action": "directory_size", "path": "<adres>",
  "size": <bajty>}` aktualizuje model paneli pokazujących katalog nadrzędny
  przez `FolderBrowser.update_directory_size()` i
  `RemoteFileSystemModel.update_directory_size()` (kolumna rozmiaru),
  bez wywoływania `os.path` na adresie zdalnym. Rozmiar pozostaje widoczny do
  odświeżenia lub zmiany katalogu.
* **Suma kontrolna** — `ApplicationLogicHandler.calculate_checksum()` dla
  zaznaczonych plików zdalnych przekazuje wybór do
  `DialogHandler.calculate_checksum()`. Mieszanie plików lokalnych i zdalnych
  jest odrzucane komunikatem, a `_calculate_remote_checksum()` sprawdza
  składnię adresu, istnienie wpisu i typ pliku (katalog oraz korzeń są
  odrzucane) bez lokalnego `os.path.isfile`. Okno `ChecksumDialog` pobiera
  dostępne algorytmy z wtyczek sum kontrolnych (`crc32`, `md5`, `sha1`,
  `sha256`) i kolejkuje `TaskType.REMOTE_OPERATION` z akcją
  `calculate_checksum`; wybrane `algorithm`/`algorithms`, `show_in_dialog` i
  `save_to_file` trafiają do opcji zadania. Gdy provider deklaruje capability
  `remote.checksum`, `RemoteOperationManager` pyta najpierw `provider.checksums()`
  o sumy z metadanych; brakujące algorytmy (np. zawsze `crc32`, a w Google
  Drive natywne dokumenty) są liczone przez strumieniowe
  `provider.download_stream()` do obiektu `_ChecksumSink` (`hashlib`/`zlib`),
  bez zapisywania danych na dysku lokalnym, a wyniki są scalane w kolejności
  wybranych algorytmów. Postęp wynika z rozmiarów wpisów (również przy plikach
  obsłużonych wyłącznie z metadanych), a `_checkpoint(task_context)` sprawdza
  pauzę i anulowanie przed każdym fragmentem; po anulowaniu strumienia sesja
  jest zamykana.
  Wynik `{"action": "calculate_checksum", "results": {"<adres>": {"<algorytm>":
  "<hex>"}}}` trafia w `ApplicationLogicHandler._on_task_completed()` do
  `DialogHandler.show_checksum_results()`, który formatuje tekst i otwiera
  `ChecksumResultDialog` (bez okna, gdy `show_in_dialog` jest wyłączone).
  Z opcją `save_to_file` wynik jest dodatkowo zapisywany obok pliku jako
  `<nazwa>.checksum` przez `provider.upload_stream()` (istniejąca metoda
  wtyczki 1.16.0) — bez lokalnego `os.path` na adresie zdalnym. Pojedynczy
  algorytm ma format `<hex>  <nazwa>\n`, a wiele algorytmów zapisuje
  posortowane wiersze `<algorytm>: <hex>  <nazwa>\n`
  (`app/checksum_files.py`). Istniejący plik `.checksum` jest nadpisywany;
  katalog lub dowiązanie pod celem oraz błąd `upload_stream()` kończą zadanie
  błędem `RemoteOperationError`. `FolderBrowser.handle_task_completion()`
  odświeża panele po zapisie, a bez `save_to_file` obliczanie sumy pozostaje
  operacją tylko do odczytu. Lokalna ścieżka sumy kontrolnej kolejkuje jedno
  zadanie `TaskType.CHECKSUM` na plik, korzysta z
  `show_checksum_results()` i uzupełnia `algorithms` z wybranego `algorithm`;
  przy `save_to_file` `ApplicationLogicHandler._on_task_completed()` zapisuje
  plik `write_local_checksum()` (z `extended_path` dla długich ścieżek
  Windows), nadpisuje istniejący `.checksum`, a błąd zapisu zgłasza
  przetłumaczonym komunikatem bez lokalnego I/O na adresach zdalnych.
* **Wyszukiwanie plików** — `ApplicationLogicHandler.start_file_search()` nie
  jest już blokowane przez panel zdalny. `DialogHandler.start_search()` czyta
  opcje `SearchDialog` (w tym `file_name`, `file_name_case_sensitive`/`case_sensitive`,
  `extension`, `extension_case_sensitive` i `exclude_paths`), waliduje początek
  ścieżki i po `ensure_session()` kolejkuje `TaskType.SEARCH` z akcją `search`
  i bez `plugin_id` lokalnej wtyczki. Dla `ftp://`/`ftps://`/`sftp://`
  `SearchDialog` wyłącza lokalny przycisk wyboru katalogu. `TaskQueueManager`
  kieruje zadania `SEARCH` z adresem zdalnym do `RemoteOperationManager`
  (bez wtyczki `org.quickfile.search_standard`), a zdarzenia `item_found` z
  `Task.emit_data_event()` są przekazywane przez `task_data_event` z wątku
  roboczego do wątku Qt i trafiają do `SearchResultsPanel` tylko dla aktywnego
  zadania wyszukiwania. `RemoteOperationManager._search()` sprawdza istnienie
  katalogu startowego (korzeń `/` może być skanowany). Gdy provider deklaruje
  capability `remote.search` i ma metodę `search()`, host przekazuje mu
  znormalizowane opcje (`file_name`, `case_sensitive`, `extensions`,
  `extension_case_sensitive`, `include_hidden`, `exclude_paths`) i ponownie
  filtruje zwrócone wpisy (ścieżka pod katalogiem startowym, katalogi, ukryte
  pliki, nazwa, rozszerzenie i wykluczenia), emitując `item_found` bez
  duplikatów. W przeciwnym razie (FTP/FTPS/SFTP) iteracyjnie listuje drzewo
  przez `provider.listdir()` bez lokalnego I/O i pomija katalogi będące
  dowiązaniami symbolicznymi oraz już odwiedzone ścieżki. Filtr nazwy używa
  `fnmatchcase` (z `casefold`, gdy wielkość liter jest ignorowana), opcjonalny
  filtr rozszerzeń rozdziela wpisy przecinkami, średnikami lub spacjami i
  uwzględnia `extension_case_sensitive`, a `exclude_paths` przyjmuje adresy
  zdalne tego samego połączenia, ścieżki absolutne i względne. Domyślnie
  uwzględniane są pliki ukryte (`include_hidden=True`). Przed każdym katalogiem
  i wpisem wywoływany jest `_checkpoint(task_context)`, a postęp zadania
  kończy się wartością 100. Wynik akcji to
  `{"action": "search", "path": "<adres>", "count": <liczba>}`, a wyszukiwanie
  nie odświeża paneli.
* **Porównywanie plików i katalogów** — `ApplicationLogicHandler.compare_selected_items()`
  obsługuje dwa zaznaczone elementy oraz jeden element porównywany z panelem
  nieaktywnym. Pary wyłącznie lokalne nadal korzystają z lokalnego
  `FileComparator`, a jeżeli którykolwiek element lub drugi panel jest zdalny,
  `DialogHandler.compare_paths()` waliduje oba wpisy i kolejkuje
  `TaskType.REMOTE_OPERATION` z akcją `compare` (obsługiwane są pary
  zdalne-zdalne, mieszane lokalno-zdalne oraz jeden zaznaczony element z
  panelem nieaktywnym). Dla ścieżek zdalnych drugiego panelu nazwa i ścieżka
  są budowane przez `posixpath` i `build_remote_path()`; żaden adres
  `ftp://`/`ftps://`/`sftp://` nie trafia do `os.path` ani lokalnego otwierania
  plików. Przed porównaniem sprawdzane są sesje paneli dla obu użytych
  połączeń, istnienie wpisów oraz ich typ; dowiązania symboliczne są
  odrzucane jako `other`, a porównanie pliku z katalogiem kończy się
  komunikatem błędu. `RemoteOperationManager._compare()` pobiera wpisy przez
  `provider.listdir()` (dla pary zdalnej) albo lokalne `os.scandir()` (dla
  pary lokalnej), traktuje zdalny korzeń `/` jako katalog, a pliki porównuje
  strumieniowo przez SHA-256: zdalne przez `provider.download_stream()` bez
  zapisu na dysk lokalny, lokalne przez odczyt fragmentów. Postęp wynika z
  rozmiarów obu plików, a `_checkpoint(task_context)` obsługuje pauzę i
  anulowanie (anulowanie strumienia zamyka sesję). Porównanie katalogów jest
  iteracyjne, pomija nieprawidłowe nazwy, nigdy nie podąża za dowiązaniami
  symbolicznymi po żadnej stronie i chroni się przed ponownym porównaniem tej
  samej pary przez zbiór `visited`. Raport ma strukturę zgodną z
  `CompareDialog`: `left_only`, `right_only`, `diff_files`, `same_files`,
  `common_dirs`, `common_files`, `common_funny` i `subdirs`; pliki o tej samej
  nazwie są porównywane po SHA-256, a niezgodne typy trafiają do
  `common_funny`. Wynik akcji to
  `{"action": "compare", "kind": "file", "left": ..., "right": ...,
  "identical": <bool>}` albo
  `{"action": "compare", "kind": "directory", "left": ..., "right": ...,
  "report": {...}}`. `ApplicationLogicHandler._on_task_completed()` przekazuje
  wynik do `DialogHandler.show_comparison_result()`, który pokazuje
  `QMessageBox` dla plików albo `CompareDialog` dla katalogów; podkatalogi
  budują ścieżki wyświetlane przez `posixpath` dla adresów zdalnych. Operacja
  jest tylko do odczytu i nie odświeża paneli.
* **Usuń** — okno potwierdzenia informuje, że operacja jest trwała, a katalogi
  są usuwane wraz z zawartością. **FTP/FTPS/SFTP nie mają kosza** — dla tych
  providerów usunięcie jest zawsze nieodwracalne i nie tworzy kopii lokalnej
  ani zdalnej. `DialogHandler._delete_remote_items()` sprawdza otwartą sesję
  i wybiera akcję `trash` tylko wtedy, gdy wszystkie zaznaczone ścieżki należą
  do tej samej sesji, a provider deklaruje capability `remote.trash`
  (lub legacy `supports_trash() is True`); w przeciwnym razie pozostaje
  trwała akcja `delete`. `RemoteOperationManager`
  najpierw przechodzi drzewo, potem usuwa pliki i na końcu katalogi
  (`DELE`/`RMD` dla FTP, SFTP `remove`/`rmdir`). Dowiązanie symboliczne jest
  usuwane jako liść (`remove` bez wchodzenia w cel), także wtedy, gdy wskazuje
  katalog; jego cel pozostaje nietknięty.
  Anulowanie jest sprawdzane przed każdym elementem; częściowo wykonane
  usuwanie zostaje na serwerze i widać je po odświeżeniu.
* **Kosz (Google Drive)** — kontrakt `RemoteFileSystem` definiuje
  `RemoteTrashEntry`, capability `remote.trash` (`supports_trash()` domyślnie
  `False` jako zgodność dla starszych odbiorców), `trash()`,
  `list_trash()`, `restore_from_trash()`, `delete_from_trash()` i
  `empty_trash()` (domyślnie błąd „This remote file system does not support a
  trash.”). Akcja `operations.trash` (`Trash...`) wywołuje
  `ApplicationLogicHandler.open_remote_trash()` i
  `DialogHandler.set_remote_trash()`, które wymagają otwartej sesji z koszem i
  otwierają `RemoteTrashDialog` (`ui/remote_trash_dialog.py`) z listą wpisów,
  przywracaniem, trwałym usuwaniem po potwierdzeniu, opróżnianiem kosza po
  potwierdzeniu, odświeżaniem i zamykaniem. Akcja `trash` w
  `RemoteOperationManager` przenosi wpisy do kosza bez schodzenia w głąb
  katalogów, walidując je przed pierwszą mutacją, z postępem, pauzą i
  anulowaniem. Provider Google Drive implementuje ten kontrakt przez Drive API
  (`trashed=true`/`false`, `DELETE` i `files.emptyTrash`).

* **Historia wersji (Google Drive)** — akcja `operations.versions`
  (`Operations → Version History...`) wywołuje
  `ApplicationLogicHandler.open_remote_versions()` i
  `DialogHandler.set_remote_versions()` dla zaznaczonego lub aktywnego pliku
  zdalnego z otwartą sesją deklarującą `remote.versions` (katalogi są
  odrzucane). Okno `RemoteVersionsDialog` (`ui/remote_versions_dialog.py`)
  pokazuje tabelę wersji, pobiera zaznaczoną wersję do pliku lokalnego przez
  plik tymczasowy `.qfpart` i przywraca ją po potwierdzeniu, odświeżając listę
  oraz panele. Błędy providera są wyświetlane w oknie ostrzeżenia.

Wszystkie akcje wywołują `ensure_session()`, więc brak hasła jest uzupełniany
przed rozpoczęciem zadania. Operacje działają w wątku puli zadań, raportują
postęp i mogą być wstrzymane lub anulowane. Po sukcesie oba panele są
odświeżane; wyjątkiem są operacje tylko do odczytu — pomiar rozmiaru katalogu
aktualizuje wyłącznie kolumnę rozmiaru w panelach pokazujących katalog
nadrzędny, żeby nie wyczyścić wyniku, wyszukiwanie strumieniuje wyniki do
`SearchResultsPanel` bez odświeżania paneli, a obliczanie sumy kontrolnej bez
`save_to_file` nie odświeża paneli i pokazuje wynik w
`ChecksumResultDialog`; z zapisem `.checksum` panele są odświeżane, żeby
nowy plik był widoczny. Porównywanie plików i katalogów jest tylko do odczytu
i również nie odświeża paneli. Korzeń zdalny (`/`) nie może być zmieniany ani
usunięty, ale może być skanowany przez pomiar rozmiaru, wyszukiwanie oraz
porównywanie katalogów, a przy obliczaniu sumy kontrolnej jest odrzucany jako
nieplik.

## Synchronizacja folderów

Synchronizację obsługuje wspólny silnik `app/remote/sync.py` (`SyncEngine`),
wywoływany przez `DirectorySynchronizer` z zadania `TaskType.SYNC`
(`DialogHandler.synchronize_directories()`). Silnik obsługuje pary
lokalna↔lokalna, lokalna↔zdalna i zdalna↔zdalna; strona zdalna korzysta
wyłącznie z kontraktu `RemoteFileSystem`, a adresy zdalne nigdy nie trafiają
do `os`, `shutil`, `pwd`/`grp` ani lokalnych wtyczek. `MainWindow` przekazuje
`DirectorySynchronizer` menedżer `FolderBrowser.remote_sessions`, a przed
uruchomieniem synchronizacji z panelem zdalnym `DialogHandler` upewnia się,
że sesje obu paneli są otwarte (`_ensure_compare_sessions()`).

Tryby i opcje (`options` zadania, okno `SyncDialog`):

* kierunek jednokierunkowy (`left_to_right`/`direction: "ltr"` albo
  `right_to_left`/`direction: "rtl"`) lub dwukierunkowy (`two_way`),
* `include_subdirs`, filtry `include_patterns`/`filters` (wzorce nazw lub
  ścieżek względnych rozdzielane przecinkami), `exclude_patterns`,
  `exclude_hidden` (pomija ukryte pliki i foldery wraz z zawartością),
  `min_size`/`max_size` w bajtach,
* `delete` — usuwanie elementów nieobecnych w źródle (w trybie
  dwukierunkowym propagowanie usunięć),
* `by_content` — porównywanie zawartości plików przez SHA-256 zamiast rozmiaru
  i znacznika czasu (strumieniowo przez `download_stream()` dla strony
  zdalnej),
* `conflict_policy`: `newer` (domyślnie — wygrywa nowszy plik), `left`, `right`
  lub `skip`.

Drzewa obu stron są skanowane płasko do mapy ścieżek względnych POSIX;
katalogi są tworzone od najpłytszych, pliki kopiowane przez pliki częściowe
`.name.qfpart` (lokalnie) albo `path.qfpart` (zdalnie) i atomowo zastępowane,
a usuwanie plików i katalogów odbywa się od najgłębszych. Dowiązania
symboliczne są pomijane i nigdy nie są podążane. Usuwanie respektuje filtry:
wykluczone elementy nie są kasowane, a niepusty katalog lokalny lub zdalny
zostaje zachowany. Postęp, pauza i anulowanie działają przez `task_context` i
`progress_callback`; po błędzie uwierzytelnienia sesja zdalna jest zamykana
przez `RemoteSessionManager.close()`.

W trybie dwukierunkowym z `delete` silnik korzysta z trwałego snapshotu
`~/.config/QuickFile/sync_state.json` (`app/remote/sync_state.py`,
`SyncStateStore`): zapis atomowy z uprawnieniami `0600`, zawiera wyłącznie
względne ścieżki, rodzaje wpisów, rozmiary i czasy modyfikacji (bez haseł i
innych sekretów). Brak wpisu w snapshocie oznacza nowy plik i skopiowanie go
na drugą stronę. Jeśli plik istniał po obu stronach przy poprzedniej
synchronizacji i zniknął z jednej strony, a druga strona jest niezmieniona,
usunięcie jest propagowane; gdy druga strona została zmodyfikowana, powstaje
konflikt modyfikacja–usunięcie rozstrzygany polityką `conflict_policy`
(`newer` i preferowana strona zachowują zmodyfikowany plik, przeciwstawna
strona usuwa go, `skip` zostawia obie strony bez zmian). Istniejący
`DirectorySynchronizerError` i komunikat sukcesu pozostają zgodne z
dotychczasowym kontraktem zadania, a `FolderBrowser` odświeża oba panele po
zakończeniu `TaskType.SYNC`.

## Ulubione zdalne

`ApplicationLogicHandler.add_favorite()` zapisuje bieżący adres aktywnego
panelu — również `ftp://...`, `ftps://...` i `sftp://...` — w `favorites.json`
przez `FavoritesManager`. Wpis jest zwykłym ciągiem znaków bez hasła i frazy
klucza, a `FavoritesManager` nie przekazuje go do `os.path`, `shutil` ani
lokalnych wtyczek. Ulubione lokalne i zdalne trafiają do tej samej listy.

`DialogHandler.open_favorites_dialog()` po wybraniu adresu zdalnego wywołuje
`FolderBrowser.open_remote_path()` zamiast lokalnej nawigacji. Panel przełącza
się na `RemoteFileView`, który dla istniejącej sesji od razu listuje katalog,
a bez sesji pyta o hasło lub frazę klucza (z uwzględnieniem zapisanego hasła i
magazynu) albo zgłasza brak profilu. Adres niepoprawny składniowo trafia do
stanu błędu panelu (czerwone pole ścieżki) zamiast wyjątku.

`FavoritesManager` prowadzi równolegle listę ostatnio używanych ścieżek w
`~/.config/QuickFile/recent_paths.json` (maksymalnie 20 wpisów, bez
duplikatów, od najnowszego; uszkodzony plik jest ignorowany). `FolderBrowser`
zapisuje tam wyłącznie znormalizowane adresy zdalne po udanym wczytaniu
katalogu (`path_loaded`), więc lokalne ścieżki i nieudane próby nie trafiają do
listy, a adresy zdalne nadal nie przechodzą przez `os`, `shutil`, `pwd`/`grp`
ani lokalne wtyczki. Okno `FavoritesDialog` pokazuje sekcję `Recent paths`
z tym samym filtrem tekstowym, dwuklikiem/Enter otwierającym wpis oraz
przyciskiem `Clear Recent`; wybrana ścieżka jest otwierana tą samą ścieżką co
ulubiona (zdalna przez `open_remote_path()`, lokalna przez
`navigate_to_path()`).

## Szybkie przełączanie profili

`File → Switch Remote Profile...` (`file.switch_profile`, domyślnie
`Ctrl+Shift+P`) oraz akcja `ApplicationLogicHandler.switch_remote_profile()`
otwierają wybór zapisanego profilu z `RemoteProfileStore.list_profiles()`.
Bieżący profil aktywnego panelu jest zaznaczony domyślnie. Dla już otwartej
sesji przełączenie tylko przenosi panel na zapamiętaną ścieżkę bieżącego
profilu albo na `start_path` wybranego profilu bez ponownej autoryzacji. Bez
sesji profil jest otwierany przez `RemoteSessionManager`: najpierw używany jest
zapisany sekret z odblokowanego magazynu (w razie blokady pytanie o hasło
główne), dla OAuth zapisany credential albo autoryzacja w przeglądarce, dla
agenta SSH lub klucza bez frazy puste hasło, a w pozostałych przypadkach
pytanie o hasło lub frazę klucza. Brak profili, anulowanie i błąd sesji nie
zmieniają aktywnego panelu; błąd sesji jest pokazywany w `QMessageBox` z
przetłumaczonym tytułem.

## Panele i wątki

`RemoteFileView` (`browser/remote_view.py`) implementuje ten sam interfejs co
lokalny widok (`AbstractFileView`), więc `PanelWidget` nie musi znać
szczegółów protokołu. Panel przełącza się między widokiem lokalnym a zdalnym
na podstawie prefiksu adresu.

* Listowanie odbywa się w `QThreadPool`, nigdy w wątku UI.
* Wynik spóźniony (użytkownik zdążył zmienić katalog) jest odrzucany przez
  numer żądania.
* `PanelWidget` przekazuje do `FolderBrowser` sygnały panelu
  (`path_changed`, `file_selected`, `file_open_requested`), a nie sygnały
  konkretnego widoku.
* Dwuklik na katalogu wchodzi do niego; dwuklik na pliku nie przekazuje adresu
  URL do systemu operacyjnego. Pliki zdalne są otwierane w podglądzie lub
  edytorze przez prywatną kopię tymczasową (`RemoteDocumentManager`); adres
  `ftp://...`/`sftp://...` nigdy nie trafia do `os`, `shutil` ani lokalnych
  wtyczek.
* Dowiązania symboliczne mają w kolumnie typu `Link to Folder`, `Link to File`
  albo `Broken Link`, ikonę `SP_DirLinkIcon`/`SP_FileLinkIcon` i podpowiedź
  `Link target: {target}`, gdy serwer podał cel. Kolumna rozmiaru dla linku do
  katalogu pozostaje pusta, a dwuklik wchodzi w link katalogowy jak w katalog.
* Model zdalny ma dynamiczne kolumny `Permissions`, `Owner` (UID) i `Group`
  (GID) włączane ustawieniami `show_permissions_column`, `show_uid_column`
  i `show_gid_column`; `file_permissions_display_mode` przełącza uprawnienia
  między trybem symbolicznym (`rwxr-xr-x`) a numerycznym (`755`).
  `RemoteFileView.update_view_settings()` odświeża model i układ kolumn bez
  restartu, a `ColumnWidthPersistence` zapisuje szerokości pod stabilnymi
  nazwami `permissions`/`owner`/`group` (domyślnie 100/120/120).
* `go_up`, `go_home` i `go_root` poruszają się po ścieżce zdalnej i zatrzymują
  się na `/`.

## Ochrona operacji lokalnych

`ApplicationLogicHandler._remote_action_blocked()` sprawdza ścieżki aktywnego
panelu oraz — dla operacji dwupanelowych — panel nieaktywny. Gdy którakolwiek
ścieżka jest zdalna, operacja jest przerywana z komunikatem
„Ta operacja nie jest jeszcze obsługiwana dla plików zdalnych.”

Dotyczy to m.in. terminala, archiwizacji oraz lokalnego edytora atrybutów.
Dzięki temu `ftp://...` nigdy nie trafia do `os`, `shutil`, `pwd`/`grp` ani
lokalnych wtyczek.

Kopiowanie, przenoszenie i synchronizacja są wyjątkami: `copy_selected_item()` i
`move_selected_item()` nie są już blokowane, ale zamiast lokalnej wtyczki
uruchamiają `RemoteTransferManager`, a `synchronize_directories()` uruchamia
zadanie `TaskType.SYNC` obsługiwane przez `SyncEngine`/`DirectorySynchronizer`.
Dzięki temu F5, F6 i synchronizacja obsługują wszystkie kierunki —
lokalny↔zdalny oraz zdalny↔zdalny — a pozostałe operacje nadal nie trafiają do
kodu lokalnego.

Tworzenie pliku, katalogu, dowiązania symbolicznego, zmiana nazwy, zmiana
uprawnień, zmiana właściciela/grupy, pomiar rozmiaru katalogu, wyszukiwanie,
właściwości, ulubione i usuwanie również mają osobne gałęzie zdalne
(`RemoteOperationManager`, `DialogHandler`, `FolderBrowser.open_remote_path()`).
Ich lokalne odpowiedniki pozostają bez zmian, a mieszane zaznaczenie
lokalno-zdalne jest odrzucane z komunikatem.
`ActionLogger` nie przepuszcza adresów zdalnych przez lokalne sprawdzanie
ścieżek (`os.path`/`pathlib`).

Operacje zdalne są podzielone na wyspecjalizowane moduły: `app/remote/operation_support.py`
zawiera wspólny stan providerów, `RemoteOperationError`, `_checkpoint()` i zamykanie sesji;
`app/remote/operations.py` definiuje `RemoteOperationManager` (dyspozytor i mutacje),
a `app/remote/checksum_operations.py`, `app/remote/search_operations.py` i
`app/remote/compare_operations.py` dostarczają mixiny dla sum kontrolnych, wyszukiwania
i porównywania. `RemoteOperationError` pozostaje importowany z `app/remote/operations.py`
dla zgodności z istniejącymi wywołaniami. Powtarzalne walidacje adresu zdalnego i komunikaty
okien w `DialogHandler` przechodzą przez `_resolve_remote_entry_for_dialog()`,
`_show_remote_warning()` i `_show_comparison_warning()`.

## Ograniczenia etapu

* Wznowienie transferu opiera się na rozmiarze pliku `.qfpart` i nie
  porównuje sum kontrolnych ani znaczników czasu; przenoszenie znaczników czasu
  działa najlepiej, jak pozwala serwer (FTP: `MFMT`, opcjonalne).
* FTPS weryfikuje certyfikat serwera wobec systemowych CA i nazwy hosta;
  certyfikat self-signed, z nieznanego CA lub z niezgodną nazwą hosta wymaga
  potwierdzenia w `CertificateDialog` i zapisania odcisku w
  `~/.config/QuickFile/known_certificates`. Zmieniony certyfikat jest
  odrzucany bez okna i bez nadpisywania pliku; zaufanymi wpisami można
  zarządzać w `Options → Manage FTPS Certificates...`. Unieważnienie jest
  sprawdzane best-effort przez OCSP i CRL (`app/remote/revocation.py`);
  certyfikat uznany za unieważniony jest odrzucany przed logowaniem, a brak
  danych, błąd pobrania lub nieaktualna odpowiedź nie blokuje połączenia.
  Obsługiwane są bezpośredni wystawca z `caIssuers` (albo certyfikat
  self-signed) i pełne CRL; brak `caIssuers` dla certyfikatu wystawionego
  przez CA, CRL pośrednie/partycjonowane, delta CRL i OCSP stapling pozostają
  poza zakresem.
* SFTP obsługuje hasło, jawnie wskazany klucz prywatny z profilu (z opcjonalną
  frazą hasła), agenta SSH (`use_agent`) oraz `~/.ssh/config` (`use_ssh_config`)
  z opcjami `HostName`, `User`, `Port`, `IdentityFile`, `ProxyJump`
  i `ProxyCommand`. `ProxyJump` obsługuje łańcuch hostów pośrednich przez
  kanały `direct-tcpip`, weryfikuje ich klucze hostów i loguje je kluczem
  z agenta albo `IdentityFile` bez fallbacku do hasła docelowego;
  `ProxyCommand` rozwija tokeny `%%`, `%h`, `%n`, `%p` i `%r` i uruchamia
  lokalne polecenie przez powłokę. Zagnieżdżone opcje proxy w blokach hostów
  pośrednich nie są rozwijane. Automatyczne wyszukiwanie kluczy w `~/.ssh`
  pozostaje wyłączone. Nowy klucz hosta wymaga potwierdzenia w oknie
  `HostKeyDialog` z hostem, typem klucza i odciskiem `SHA256:...` (dla
  rozwiązanej nazwy hosta i portu); zmieniony klucz jest odrzucany bez okna.
  Zaufanymi wpisami QuickFile można zarządzać w
  `Options → Manage SSH Host Keys...`, natomiast systemowy `~/.ssh/known_hosts`
  pozostaje tylko do odczytu.
* Dowiązania symboliczne: SFTP rozwiązuje cel przez `readlink`/`stat` i
  oznacza nierozwiązywalne linki jako uszkodzone, natomiast FTP/FTPS pokazuje
  tylko metadane z `MLSD`/`LIST` i nie rozwiązuje celu, więc link do katalogu
  jest tam traktowany jak plik. Host zachowuje same dowiązania w rekurencyjnych
  transferach (pobieranie, wysyłanie, kopiowanie i przenoszenie zdalne), nie
  podążając za celem ani nie usuwając go; surowy cel jest zapisywany w nowym
  linku, a linki bez znanego celu są pomijane z ostrzeżeniem. Tworzenie
  dowiązania z menu jest dostępne przez SFTP (`sftp.symlink`) oraz FTP/FTPS z
  `SITE SYMLINK` (ProFTPD `mod_site_misc`); serwer bez tej komendy zwraca
  czytelny błąd. Interfejs wymaga istniejącego celu i zapisuje go względem
  katalogu linku; nie tworzy celowo uszkodzonych dowiązań. Host nadal odmawia
  zapisu przez zdalne dowiązanie katalogowe i wznawiania do dowiązania
  `.qfpart`, a usuwanie traktuje link jak liść.
* FTP/FTPS/SFTP nie mają kosza zdalnego: ich usuwanie jest zawsze trwałe i
  nieodwracalne, bez kopii bezpieczeństwa. Kosz jest obsługiwany tylko przez
  providerów deklarujących capability `remote.trash` (Google Drive). Uprawnienia,
  właściciel, grupa i tryb (`owner`, `group`,
  `mode`) pochodzą wyłącznie z serwera; FTP/FTPS zależy od faktów
  `MLSD`/`LIST`. Zmiana uprawnień wymaga `SITE CHMOD`, a zmiana
  właściciela/grupy `SITE CHOWN`/`SITE CHGRP` (serwer bez wsparcia zwraca
  czytelny błąd). Dla SFTP wymagane są numeryczne UID/GID, a nazwy właściciela
  i grupy nie są rozwiązywane lokalnie.
* Pomiar rozmiaru katalogu zdalnego sumuje rozmiary plików zwracane przez
  `listdir()` i pomija dowiązania symboliczne bez podążania za nimi. Wymaga
  prawa odczytu każdego skanowanego katalogu; błąd listowania przerywa zadanie.
  Wynik jest trzymany w modelu panelu tylko do następnego odświeżenia lub
  zmiany katalogu i nie jest zapisywany w ustawieniach.
* Wyszukiwanie zdalne nie korzysta z lokalnej wtyczki `search_standard`, nie
  otwiera plików i nie sprawdza ich zawartości ani metadanych uprawnień z
  formularza `SearchDialog` (obsługiwane są nazwa, rozszerzenie i wykluczone
  ścieżki). Dowiązania symboliczne katalogów nie są przeszukiwane; pliki będące
  dowiązaniami mogą trafić do wyników, jeśli pasują do filtra. Błąd listowania
  któregokolwiek katalogu przerywa zadanie, a już znalezione wyniki pozostają w
  panelu.
* Porównywanie zdalne porównuje pliki wyłącznie po zawartości (SHA-256) i nie
  używa rozmiaru ani czasu modyfikacji jako kryterium. Dowiązania symboliczne
  po obu stronach są traktowane jako `other` i nigdy nie są podążane; katalogi
  porównywane są parami o tej samej nazwie, a wpisy obecne tylko po jednej
  stronie trafiają odpowiednio do `left_only`/`right_only`. Wynik nie jest
  zapisywany na dysku ani w panelach, a błąd listowania lub odczytu przerywa
  zadanie.

## Testy

* `tests/unit/test_sftp_provider.py` — w procesie testowym działa prawdziwy
  serwer SSH/SFTP z Paramiko: logowanie hasłem, kluczem publicznym (klucz
  jawny i zaszyfrowany frazą) oraz kluczem z agenta SSH (także pusty agent i
  brak fallbacku do hasła), rozwiązywanie aliasu, portu, użytkownika i
  `IdentityFile` z `~/.ssh/config`, łańcuch `ProxyJump` z weryfikacją kluczy
  hostów pośrednich, agentem SSH i brakiem fallbacku do hasła oraz
  `ProxyCommand` z rozwinięciem tokenów i zamykaniem procesu, brak/błędna
  fraza i uszkodzony plik klucza, potwierdzanie i
  odrzucanie nieznanego klucza hosta (Trust/Cancel/brak callbacku, bez
  wysłania poświadczeń), zapis i ochrona klucza hosta (także pod rozwiązaną
  nazwą hosta i portem) po udanym logowaniu, odrzucenie zmienionego klucza bez
  okna i bez uwierzytelnienia, listowanie z metadanymi i UTF-8, pobieranie,
  wysyłanie, wznawianie od `offset`, ustawianie czasu modyfikacji,
  `mkdir`/`rename`/`remove`, strumienie `download_stream`/`upload_stream`,
  kopiowanie `copy_file` z wznowieniem, anulowanie i ponowne łączenie po
  błędzie. Testy dowiązań symbolicznych sprawdzają cele względne,
  bezwzględne, katalogowe, uszkodzone, zapętlone i poza katalogiem testowym,
  brak wsparcia `readlink`, tworzenie dowiązań plików i katalogów przez
  `create_symlink()`, `create_file()` (pusty plik, odmowa nadpisania
  istniejącego wpisu i walidacja ścieżki), pobieranie i usuwanie linku bez
  modyfikowania celu, a także metadane `owner`/`group`/`mode` (dla linku z
  `lstat`), zmianę
  uprawnień przez `set_permissions()` oraz zmianę właściciela/grupy przez
  `set_ownership()` (`chown` z oboma identyfikatorami, zachowanie drugiej
  strony przez `stat`, walidację UID/GID i raportowanie błędów).
* `tests/unit/test_remote_permissions_dialog.py` — parsowanie i walidacja
  trybu ósemkowego, wstępne wypełnienie bieżącymi uprawnieniami oraz
  odrzucanie nieprawidłowego tekstu w `RemotePermissionsDialog`.
* `tests/unit/test_remote_ownership_dialog.py` — walidacja i normalizacja
  właściciela/grupy (nazwy dla FTP, numeryczne identyfikatory dla SFTP),
  wstępne wypełnienie bieżącymi wartościami oraz odrzucanie pustych i
  nieprawidłowych danych w `RemoteOwnershipDialog`.
* `tests/unit/test_remote_ssh_config.py` — brak pliku configu, dopasowanie
  bloków `Host` i wildcardów, pierwszeństwo użytkownika i portu z profilu,
  rozwinięcie `IdentityFile`, parsowanie i rozwinięcie tokenów `ProxyJump`
  (wiele hostów, `ssh://`, IPv6, `none`, pierwszeństwo pierwszej dyrektywy
  proxy), zachowanie surowych tokenów `ProxyCommand`, błędny port, nieprawidłowy
  `ProxyJump` i uszkodzony plik oraz wybór klucza w `profile_identity_file`
  (jawny klucz, pierwszy istniejący z configu, pomijanie przy agencie).
* `tests/unit/test_host_key_dialog.py` — treść okna potwierdzenia (host, typ
  klucza, odcisk `SHA256:...`), domyślny `Cancel`, przyciski `Trust`/`Cancel`
  oraz przeniesienie wywołania z wątku roboczego na wątek GUI i podłączenie
  mostu w głównym oknie.
* `tests/unit/test_certificate_dialog.py` — treść okna potwierdzenia
  certyfikatu FTPS (host, wystawca, odcisk `SHA256:...`), domyślny `Cancel`,
  przyciski `Trust`/`Cancel` oraz przeniesienie wywołania z wątku roboczego na
  wątek GUI i podłączenie mostu w głównym oknie.
* `tests/unit/test_remote_ssh_keys.py` — wczytywanie kluczy RSA jawnych
  i zaszyfrowanych, rozróżnianie braku/błędnej frazy od uszkodzonego pliku
  oraz rozwinięcie `~`.
* `tests/unit/test_remote_known_hosts.py` — parsowanie wpisów (w tym
  zahaszowanych i `@revoked`), pomocnicze nazwy hostów i odciski `SHA256:...`,
  pomijanie komentarzy/uszkodzonych linii, usuwanie pojedynczego wpisu
  z zachowaniem reszty, atomowy zapis `0600` i sprzątanie plików tymczasowych
  po błędzie.
* `tests/unit/test_known_hosts_dialog.py` — lista wpisów z odciskiem,
  usuwanie po potwierdzeniu, rezygnacja i komunikaty błędów.
* `tests/unit/test_remote_known_certificates.py` — nazwy hostów i odciski
  `SHA256:...`, parsowanie i pomijanie uszkodzonych linii, zastępowanie
  wpisu, usuwanie, atomowy zapis `0600` i sprzątanie plików tymczasowych po
  błędzie.
* `tests/unit/test_remote_revocation.py` — brak punktów unieważnienia,
  wykrywanie unieważnienia przez podpisany CRL i przez OCSP (`POST`), czysty
  CRL i OCSP `GOOD`, fallback z niedziałającego OCSP do CRL, pomijanie CRL
  z błędnym podpisem lub przeterminowanego, odpowiedź OCSP dla innego
  certyfikatu, odrzucanie niebezpiecznych adresów (`file`, `ftp`, `data`,
  dane logowania w URL) przed pobraniem, limit rozmiaru odpowiedzi oraz
  odrzucanie niedozwolonych schematów w `_fetch_url`.
* `tests/unit/test_known_certificates_dialog.py` — lista certyfikatów FTPS
  z odciskiem, usuwanie po potwierdzeniu, rezygnacja i komunikaty błędów.
* `tests/unit/test_remote_paths.py` — składnia adresów, normalizacja, brak
  danych uwierzytelniających.
* `tests/unit/test_remote_profiles.py` — walidacja i zapis profili bez hasła,
  domyślne wartości i trwałość `use_agent`/`use_ssh_config`, odrzucanie tych
  opcji dla FTP oraz konfliktu klucza z agentem.
* `tests/unit/test_remote_session.py` — współdzielenie sesji, przekazywanie
  callbacku potwierdzania klucza hosta i certyfikatu FTPS do nowych i
  otwartych sesji, zamykanie po błędzie logowania, integracja z magazynem
  haseł oraz odblokowywanie i czyszczenie wpisu keychaina przy blokadzie.
* `tests/unit/test_remote_keychain.py` — zapis, odczyt i usuwanie hasła
  głównego przez wstrzyknięty backend, wybór backendu dla systemu, opakowanie
  błędów, opt-in z ustawień i czyszczenie wpisu po wyłączeniu opcji.
* `tests/unit/test_remote_vault.py` — szyfrowanie kopertowe, złe hasło główne,
  wykrywanie podmiany nagłówka i ciphertextu, świeże nonce, atomowy zapis,
  uprawnienia `0600`, zmiana hasła głównego, usuwanie i czyszczenie.
* `tests/unit/test_vault_password_dialog.py` — walidacja nowego hasła głównego,
  tryb zmiany hasła i pojedyncze pole przy odblokowywaniu.
* `tests/unit/test_vault_management_dialog.py` — tworzenie i odblokowywanie
  magazynu (także z keychaina bez pytania), lista profili bez haseł, usuwanie
  wpisu i całego magazynu oraz zmiana hasła głównego.
* `tests/unit/test_remote_auto_lock.py` — domyślny limit bezczynności,
  wyłączanie zerem, przycinanie zakresu, ponowne ładowanie ustawienia,
  restart licznika po wejściu użytkownika, obsługa zdarzeń niebędących
  aktywnością, zatrzymanie filtra i podłączenie kontrolera w głównym oknie.
* `tests/unit/test_ftp_filesystem_plugin.py` — prawdziwy serwer FTP
  z `pyftpdlib` na pętli zwrotnej, `MLSD`, fallback `LIST`, UTF-8, złe hasło,
  pobieranie i wysyłanie z `REST`/offsetem, `MFMT`, `MKD`/`RNFR`/`RMD`,
  tworzenie pustego pliku przez `create_file` i odrzucanie nieprawidłowej
  ścieżki, anulowanie, odrzucenie zerwanego połączenia, a także metadane dowiązań
  symbolicznych w parserze `LIST` i faktach `MLSD`, składnię
  `SITE SYMLINK <target> <link>`, odrzucanie znaków nowej linii i błąd przy
  serwerze bez wsparcia, a także metadane `owner`/`group`/`mode` z `MLSD`
  i fallbacku `LIST`, zmianę uprawnień przez `SITE CHMOD`, zmianę
  właściciela/grupy przez `SITE CHOWN`/`SITE CHGRP` oraz mapowanie błędów
  `500`/`502`/`504`; lokalny serwer FTPS
  (`pyftpdlib` + `pyopenssl`) sprawdza weryfikację certyfikatu wobec
  systemowego CA i nazwy hosta (także niezgodnej nazwy), okno
  Trust/Cancel/brak callbacku przed wysłaniem poświadczeń, zapis odcisku
  dopiero po udanym logowaniu, ponowne użycie zapisanego odcisku, przypięcie
  połączenia danych oraz odrzucenie zmienionego certyfikatu bez okna i bez
  nadpisywania pliku. Testy unieważnienia sprawdzają lokalny serwer HTTP z CRL
  i OCSP: odrzucenie unieważnionego certyfikatu przed `USER`/`PASS`, czysty
  CRL, soft-fail przy niedostępnym dokumencie, odrzucenie unieważnionego
  zapisanego odcisku oraz brak zapisu odcisku po `Trust` dla unieważnionego
  certyfikatu.
* `tests/unit/test_remote_transfer.py` — planowanie i wykonanie transferu przez
  prawdziwy serwer FTP: drzewa katalogów, nadpisywanie, pomijanie kolizji,
  wznawianie pobierania i wysyłania z `.qfpart` (także po anulowaniu), czysta
  podmiana plików, zachowywanie i pomijanie znacznika czasu, anulowanie przed
  pierwszym plikiem oraz przenoszenie z usuwaniem źródła i zachowaniem
  pominiętych plików. Testy symlinków sprawdzają zachowanie samych dowiązań w
  pobieraniu, wysyłaniu, kopiowaniu i przenoszeniu zdalnym (w tym uszkodzone i
  katalogowe linki lokalne), zastępowanie kolizji linku, odmowę zapisu przez
  zdalne dowiązanie katalogowe i zastąpienie dowiązania `.qfpart`.
* `tests/unit/test_remote_transfer_dialog.py` — typ zadania, kierunek, limit
  prędkości, znacznik czasu oraz tryb przenoszenia okna transferu.
* `tests/unit/test_directory_synchronizer.py` — lokalna synchronizacja
  jednokierunkowa i dwukierunkowa, filtry (wzorce, ukryte, rozmiary),
  porównywanie treści, pomijanie dowiązań symbolicznych, usuwanie z
  poszanowaniem filtrów, wykrywanie usunięć ze snapshotem, konflikty
  `newer`/`left`/`right`/`skip`, konflikt modyfikacja–usunięcie, walidacja
  korzeni i opcji, anulowanie, postęp oraz format i uprawnienia
  `sync_state.json`.
* `tests/unit/test_remote_sync.py` — synchronizacja przez rzeczywisty serwer
  FTP: lokalna↔zdalna w obu kierunkach, zdalna↔zdalna, dwukierunkowa
  aktualizacja i propagacja usunięcia ze snapshotem, brak przekazywania
  adresów zdalnych do lokalnego systemu plików, zamykanie sesji po błędzie
  uwierzytelnienia oraz komunikaty o niedostępnym połączeniu i synchronizacji
  korzenia z jego podfolderem.
* `tests/unit/test_sync_dialog.py` — domyślne opcje okna synchronizacji,
  mapowanie kierunku, filtrów, limitów rozmiaru i polityki konfliktów oraz
  blokowanie wyboru kierunku przy synchronizacji dwukierunkowej.
* `tests/unit/test_remote_changes.py` — `RemoteChangesMonitor` (baseline,
  emisja zmian, przesuwanie tokenu, reset po błędzie, filtrowanie po
  capability, reakcja na otwarcie sesji, walidacja interwału) oraz odświeżanie
  paneli przez `FolderBrowser` i domyślny kontrakt `remote.changes`.
* `tests/unit/test_remote_upload_state.py` — trwały stan sesji uploadu
  (`remote_uploads.json`, atomowy zapis `0600`, filtrowanie sekretów), zapis i
  wznowienie sesji przez `RemoteTransferManager`, brak sesji dla providerów
  bez capability oraz typy `RemoteUploadSession`/`RemoteRevision`.
* `tests/unit/test_remote_versions_dialog.py` — lista wersji, pobieranie do
  pliku, potwierdzenie przywracania i raportowanie błędów.
* `tests/unit/test_remote_operations.py` — `MKD`, `create_file` (pusty plik,
  kolizja, korzeń i brak wsparcia providera), `RNFR`/`RNTO`, tworzenie
  dowiązań symbolicznych z celem względnym i walidacją połączenia, korzenia,
  kolizji i brakującego celu, usuwanie pliku i całego drzewa, kolizje nazw,
  korzeń, anulowanie, utrata sesji przy błędzie logowania, zmianę uprawnień
  (`set_permissions`, walidację trybu, brak wpisu i korzeń), zmianę
  właściciela/grupy (`set_ownership`, walidację wartości, tylko zmienione
  strony, brak wpisu i korzeń), usuwanie dowiązań symbolicznych jako
  liści bez wchodzenia w cel, pomiar rozmiaru katalogu zdalnego
  (`directory_size`: suma zagnieżdżonych plików, korzeń, podkatalog, odrzucenie
  pliku i brakującego wpisu, pomijanie dowiązań bez podążania za celem,
  postęp i anulowanie przed skanowaniem) oraz strumieniowe sumy kontrolne
  (`calculate_checksum`: wszystkie obsługiwane algorytmy, wiele plików,
  postęp, brak lokalnego otwierania plików, walidacja algorytmów i typów
  wpisów, anulowanie przed połączeniem i w trakcie strumienia z zamknięciem
  sesji oraz rzeczywisty provider FTP), a także wyszukiwanie zdalne
  (`search`: dopasowanie nazw z wielkością liter, rozszerzenia, pliki ukryte,
  wykluczenia, korzeń, pomijanie dowiązań katalogowych i ochrona przed pętlami,
  walidacja startu i wykluczeń, anulowanie, brak lokalnego otwierania plików,
  strumieniowe zdarzenia `item_found` oraz rzeczywisty provider FTP), a także
  porównywanie plików i katalogów (`compare`: pary zdalne i mieszane, SHA-256
  plików, raport katalogów z podkatalogami, pomijanie dowiązań, ochrona przed
  pętlą, postęp, anulowanie z zamknięciem sesji, brak lokalnego I/O dla
  adresów zdalnych oraz rzeczywisty provider FTP).
* `tests/unit/test_task_queue_manager.py` — odtwarzanie przerwanych uploadów,
  wznawianie po otwarciu wymaganej sesji, `resume_task`/`cancel_task` i
  czyszczenie zapisanego stanu po sukcesie/anulowaniu (z zachowaniem po
  błędzie).
* `tests/unit/test_dialog_handler.py` i
  `tests/unit/test_application_logic_handler.py` — routing operacji zdalnych i
  lokalnych, w tym tworzenie nowego pliku zdalnego, tworzenie dowiązania
  między panelami zdalnymi, odrzucanie mieszanych lokalizacji i różnych
  połączeń, zmiana właściciela/grupy przez `set_remote_ownership()`, pomiar
  rozmiaru katalogu zdalnego przez zadanie `REMOTE_OPERATION` z akcją
  `directory_size` (obok lokalnego `CALCULATE_SIZE`), aktualizacja panelu po
  zakończeniu zadania, routing sum kontrolnych dla plików zdalnych i
  lokalnych, formatowanie i pomijanie okna wyniku, dodawanie
  adresu zdalnego do ulubionych, otwieranie ulubionego adresu zdalnego przez
  `open_remote_path()` (obok lokalnej nawigacji), routing wyszukiwania
  zdalnego bez wtyczki i lokalnego z wtyczką, zdarzenia `item_found` dla
  aktywnego zadania, blokada pozostałych operacji lokalnych, domyślna
  ścieżka lokalnego dowiązania oraz porównywanie w `compare_paths()` i
  `show_comparison_result()`: sprawdzanie sesji obu paneli, walidacja typów,
  odrzucanie dowiązań i mieszanych plików/katalogów, budowanie ścieżek
  zdalnych bez `os.path`, kolejkowanie akcji `compare` i prezentacja wyniku
  w `QMessageBox`/`CompareDialog`, a także sprawdzanie sesji i kolejkowanie
  synchronizacji folderów dla paneli zdalnych; sprawdza też wybór profilu w
  `switch_remote_profile()` (brak profili, hasło z pytania i z magazynu, OAuth,
  anulowanie, błąd sesji, zachowanie bieżącego katalogu tego samego profilu).
* `tests/unit/test_favorites_manager.py` — zapis, odczyt i deduplikacja
  ulubionego adresu zdalnego bez lokalnych sprawdzeń ścieżki oraz limit,
  kolejność, usuwanie i czyszczenie ostatnich ścieżek zdalnych.
* `tests/unit/test_favorites_dialog.py` — lista ulubionych i ostatnich ścieżek,
  wspólny filtr, wybór wpisu i czyszczenie historii.
* `tests/unit/test_remote_view.py` — model, tło, brak pytania o hasło przy
  przywracaniu karty, synchroniczne `ensure_session()` przed transferem,
  użycie zapisanego hasła lub frazy hasła klucza, brak pytania dla klucza bez
  frazy, profilu agenta i niezaszyfrowanego klucza z `~/.ssh/config`, pytanie
  o frazę dla zaszyfrowanego klucza z configu oraz pytanie o hasło głównego
  i fallback po odrzuceniu; testuje też typ, ikonę, podpowiedź celu i dwuklik
  dla dowiązań symbolicznych oraz wyświetlanie zmierzonego rozmiaru katalogu
  w kolumnie rozmiaru do odświeżenia modelu.
* `tests/unit/test_remote_panel_integration.py` — przełączanie panelu między
  widokiem lokalnym i zdalnym, stan błędu dla niepoprawnego adresu, pomiar
  rozmiaru katalogu zdalnego i pokazanie wyniku w panelu, obliczanie sumy
  kontrolnej pliku zdalnego bez odświeżania paneli, przekazanie opcji wyniku
  lokalnej sumy kontrolnej oraz zapis adresu zdalnego w ulubionych i ponowne
  otwarcie go z okna ulubionych, rejestrowanie ostatnich ścieżek tylko dla
  udanych nawigacji zdalnych i przełączanie aktywnego panelu na inny profil,
  strumieniowanie wyników wyszukiwania zdalnego do panelu wyników bez
  odświeżania paneli oraz porównywanie plików i katalogów zdalnych w tle z
  pokazaniem `CompareDialog` i brakiem odświeżania paneli.
* `tests/unit/test_file_comparison.py` — zachowanie lokalnego porównywania
  (`FileComparator`/`CompareDialog`) oraz routingu ścieżek zdalnych i
  mieszanych do `DialogHandler.compare_paths()` bez przekazywania adresów
  zdalnych do `os.path`; sprawdza także brak wywołania lokalnego I/O przy
  porównaniu dwóch adresów zdalnych i budowanie ścieżki drugiego panelu.
* `tests/unit/test_remote_documents.py` — prywatna kopia tymczasowa, wspólne
  otwarcie w podglądzie i edytorze, wysyłanie zapisu, wykrywanie konfliktów,
  sprzątanie po zamknięciu oraz asynchroniczne pobieranie z postępem,
  anulowaniem i błędem bez blokowania pętli zdarzeń; obejmuje też publikowanie
  dowiązania do pliku oraz odrzucenie uszkodzonego dowiązania bez kopii.
* `tests/unit/test_remote_download_dialog.py` — tytuł, komunikat, pasek
  postępu znany/nieokreślony, przycisk `Cancel` i opóźnione zamknięcie okna
  do zakończenia transferu.
* `tests/unit/test_remote_connection_dialog.py` — profile, porty, pole klucza
  tylko dla SFTP, wybór pliku klucza, checkboxy `Use ~/.ssh/config` i
  `Use SSH agent` (widoczność tylko dla SFTP, ukrywanie hasła i klucza przy
  agencie, zapis i odczyt flag, brak sekretu w ustawieniach), walidacja
  brakującego klucza i opt-in zapisu hasła lub frazy hasła w magazynie.

`pyftpdlib` i `pyopenssl` są zależnościami wyłącznie testowymi: są
w `flake.nix` i `requirements-dev.txt`, ale nie w pakiecie aplikacji.
