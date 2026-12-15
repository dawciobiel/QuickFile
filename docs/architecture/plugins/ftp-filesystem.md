# FTP/FTPS Client

## Cel

Wbudowana wtyczka `org.quickfile.ftp_filesystem` pozwala przeglądać katalogi
oraz pobierać i wysyłać pliki na serwerze FTP i FTPS w istniejących panelach
QuickFile — bez osobnego okna przeglądarki zdalnej. Docelowo ten sam mechanizm
obsłuży SFTP.

Ten etap obsługuje **przeglądanie, pobieranie, wysyłanie, przenoszenie oraz
podstawowe operacje zdalne**. Zdalny panel wyświetla katalogi i pliki, a
F5/kopiowanie wykrywa kierunek: z panelu zdalnego do lokalnego (pobieranie)
albo z lokalnego do zdalnego (wysyłanie). F6/przenoszenie korzysta z tej samej
ścieżki i usuwa źródło dopiero po skopiowaniu wszystkich plików. Na zdalnym
panelu działają też tworzenie katalogu, zmiana nazwy i trwałe usuwanie z
potwierdzeniem. Hasła można opcjonalnie zapisywać w zaszyfrowanym magazynie
z hasłem głównym. SFTP i otwieranie zdalnych plików są kolejnymi etapami
opisanymi w TODO.

## Adres zdalny

Lokalizacja zdalna ma postać:

```
<scheme>://<profil>/<ścieżka>
```

* `<scheme>` — `ftp`, `ftps`; w przyszłości `sftp`,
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
| `username` | nazwa użytkownika; pusta oznacza logowanie anonimowe |
| `start_path` | katalog otwierany po połączeniu |

Profile są zapisywane w `settings.json` pod kluczem `remote_profiles`
(`RemoteProfileStore`). **Hasło nigdy nie trafia do `settings.json`.** Domyślnie
żyje ono wyłącznie w pamięci procesu, w obiekcie połączenia. Użytkownik może
jednak włączyć per profil zapis w osobnym, zaszyfrowanym magazynie (patrz
niżej).

Przy starcie aplikacji przywrócone karty zdalne nie pytają od razu o hasło.
Pokazują wpis `..` i czekają na odświeżenie (F5), które wywołuje pytanie o
hasło. Zapobiega to blokowaniu startu serią modalnych okien.

## Dialog połączenia

`File → Remote Connection...` otwiera `RemoteConnectionDialog`:

* wybór zapisanego profilu lub nowego połączenia,
* nazwa, protokół, serwer, port, użytkownik, ścieżka startowa i hasło,
* lista protokołów pochodzi z załadowanych wtyczek `remote_filesystem`, więc
  nie proponuje protokołu, którego nie ma czym obsłużyć,
* zapis profilu można wyłączyć; hasło nadal nie trafia do `settings.json`,
* checkbox `Remember password in the encrypted vault` jest domyślnie
  wyłączony i włącza zapis hasła dopiero po poprawnym otwarciu sesji.

Po zaakceptowaniu host tworzy sesję i — gdy zapis hasła jest włączony —
zapisuje je w magazynie (tworząc go najpierw, jeśli nie istnieje), a następnie
otwiera adres w aktywnym panelu.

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
  zapisanym hasłem pyta o hasło główne (`VaultPasswordDialog`).
* **Klucz profilu.** Wpisy są indeksowane jako `<protokół>:<nazwa małymi
  literami>`, więc hasło jest związane z protokołem i profilem.
* **Odrzucone hasło.** Jeżeli serwer odrzuci zapisane hasło, widok nadal
  przechodzi do zwykłego pytania o hasło zamiast w pętli ponawiać zapisane.
* **Zarządzanie.** `Options → Manage Saved Passwords...` otwiera
  `VaultManagementDialog`. Dialog tworzy magazyn, odblokowuje go hasłem
  głównym, pokazuje listę profili z zapisanymi hasłami (nigdy samych haseł),
  usuwa pojedynczy wpis po potwierdzeniu, zmienia hasło główne bez ponownego
  szyfrowania danych i po potwierdzeniu usuwa cały plik magazynu. Usunięcie
  magazynu działa także, gdy jest zablokowany — to jedyna droga wyjścia po
  zapomnieniu hasła głównego.

Magazyn chroni przed odczytem plików konfiguracji przez inne konto, wyciekiem
przez backup lub synchronizację dysku oraz kradzieżą nośnika. Nie chroni przed
malware działającym z uprawnieniami użytkownika, keyloggerem ani administratorem
systemu. Integracja z systemowym keychainem (Windows Credential Manager, macOS
Keychain, Linux Secret Service) pozostaje osobnym, przyszłym etapem.

## Kontrakt wtyczki

* `type`: `remote_filesystem`
* `schemes`: `["ftp", "ftps"]`
* `sandboxed`: `false` — wtyczka działa w procesie hosta, bo zwraca żywy obiekt
  połączenia, a nie zadanie IPC

Interfejs `RemoteFileSystemPlugin` z `plugins/base.py`:

* `get_schemes() -> list[str]` — schematy URL obsługiwane przez wtyczkę,
* `create_filesystem(profile: dict, password: str) -> RemoteFileSystem`.

Kontrakt połączenia (`app/plugin_system/api.py`):

* `RemoteFileSystem.listdir(path) -> list[RemoteEntry]` — serializuje wywołania
  blokadą, więc dwie strony panelu mogą współdzielić jedno połączenie,
* `RemoteFileSystem.download_file(remote_path, local_path, progress, checkpoint)`
  i `upload_file(local_path, remote_path, progress, checkpoint)` — strumieniują
  jeden plik i raportują każdy zapisany/wysłany fragment; `checkpoint` jest
  wywoływany przed każdym fragmentem, żeby host mógł wstrzymać lub anulować
  transfer,
* `RemoteFileSystem.mkdir(path)`, `remove(path, is_dir)` i
  `rename(old_path, new_path)` — pojedyncze operacje mutujące używane przez
  menedżera transferów do tworzenia katalogów i podmiany pliku tymczasowego;
  starsze providery mogą ich nie implementować i wtedy zgłaszają
  `RemoteFileSystemError`,
* `RemoteFileSystem.home() -> str` — katalog startowy z profilu,
* `RemoteFileSystem.close()` — zwalnia połączenie i nie zgłasza błędu, gdy
  połączenie już zamknięto,
* `RemoteEntry` — `name`, `path`, `is_dir`, `size`, `modified`, `permissions`;
  pola są proste, więc przyszła wtyczka sandboxowana będzie mogła przesłać je
  przez IPC bez zmian,
* `RemoteAuthenticationError` — złe dane logowania lub odrzucony klucz hosta;
  menedżer sesji zamyka wtedy połączenie, aby następne odświeżenie zapytało o
  hasło ponownie,
* `RemoteTransferCancelled` — użytkownik anulował transfer; provider zamyka
  połączenie, bo przerwane polecenie może zostawić odpowiedź na wspólnym
  kanale sterującym.

## Zachowanie providera FTP/FTPS

`plugins/org.quickfile/ftp_filesystem/1.2.0/ftp_provider.py` używa `ftplib` ze
standardowej biblioteki Pythona.

* FTP: `ftplib.FTP`, FTPS: `ftplib.FTP_TLS` z `prot_p()` po zalogowaniu.
* Najpierw `MLSD` z faktami `type`, `size`, `modify`, `perm`.
* Gdy serwer odpowie `500`, `501`, `502` lub `504`, provider przechodzi na
  `LIST` i parsuje format uniksowy. Wpisy `total ...` i nieznane formaty są
  pomijane.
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
  fragmentem sprawdza anulowanie i pauzę.
* `MKD`, `DELE`, `RMD` i `RNFR`/`RNTO` są dostępne w providerze. Korzysta z
  nich zarówno menedżer transferów (tworzenie brakujących katalogów i podmiana
  pliku tymczasowego), jak i menedżer operacji zdalnych (nowy katalog, zmiana
  nazwy, usuwanie).
* Anulowanie transferu zamyka klienta (`_reset_client`), ponieważ po przerwanym
  `RETR`/`STOR` na kanale sterującym może pozostać nieodebrana odpowiedź.
  Następna operacja łączy się ponownie i używa hasła trzymanego w pamięci.

## Transfery między panelami

`DialogHandler.copy_selected_item()` i `move_selected_item()` rozpoznają
cztery przypadki:

| Źródło | Cel | Zachowanie |
|---|---|---|
| lokalne | lokalne | dotychczasowe okno kopiowania/przenoszenia i lokalna wtyczka |
| zdalne | lokalne | pobieranie przez `RemoteTransferManager` |
| lokalne | zdalne | wysyłanie przez `RemoteTransferManager` |
| zdalne | zdalne | komunikat, że praca między serwerami nie jest jeszcze obsługiwana |

Mieszanka elementów lokalnych i zdalnych w jednym zaznaczeniu jest odrzucana.
Przed startem transferu panel zdalny wywołuje `ensure_session()`, więc brak
hasła jest uzupełniany synchronicznie, jeszcze przed pokazaniem okna.

Okno `RemoteTransferDialog` dziedziczy po `CopyDialog`, dzięki czemu działa ten
sam wybór nadpisywania, limit prędkości, pasek postępu, pauza i anulowanie.
Różnice to `TaskType.REMOTE_TRANSFER`, brak `plugin_id` oraz opcja
`direction` (`download`/`upload`). Dla przenoszenia dochodzi `move=True`,
a tytuł okna i nazwa akcji zmieniają się na „Move”/`remote_move`. Znacznik czasu
nie jest przenoszony, bo kontrakt zdalny nie ma jeszcze przenośnego pola mtime.

Menedżer transferu (`app/remote/transfer.py`) działa w wątku puli zadań:

1. Planuje całe drzewo przed zapisem: wykrywa kolizje, respektuje
   `overwrite` i tworzy listę plików oraz brakujących katalogów.
2. Tworzy katalogi lokalne przez `os.makedirs` albo zdalne przez `MKD`.
3. Pobiera plik do `.nazwa.qfpart-<uuid>` w katalogu docelowym i podmienia go
   przez `os.replace`, więc przerwany transfer nie zostawia częściowego pliku
   pod docelową nazwą.
4. Wysyła plik pod zdalną nazwę `.qfpart-<uuid>`, usuwa stary plik docelowy
   (gdy nadpisanie jest włączone) i wykonuje `RNFR`/`RNTO`. Katalogi zdalne są
   zakładane przed plikami, a nieudany transfer usuwa plik tymczasowy.
5. Raportuje postęp jako `(bieżący, ogólny, prędkość)`; `Task` i pasek
   dwupanelowy obsługują ten format. Po zakończeniu oba panele są odświeżane.

Kolizje nazw katalogu i pliku są błędem planowania zamiast cichego nadpisania.
Niebezpieczne nazwy zwrócone przez serwer (`.`/`..`, ukośnik lub backslash) są
pomijane zarówno przy `MLSD`, jak i przy fallbacku `LIST`, żeby nie mogły
wybrać ścieżki poza katalogiem docelowym.

## Przenoszenie między panelami

F6/menu Przenieś używa tej samej ścieżki co kopiowanie, ale zadanie dostaje
`move=True`. Menedżer najpierw wykonuje cały transfer, a źródło usuwa dopiero
po jego sukcesie:

* Usuwane są wyłącznie pliki faktycznie skopiowane. Plik pominięty przy
  kolizji zostaje na miejscu, a jego katalog nie znika, bo `RMD`/`rmdir` nie
  usuwa niepustego katalogu.
* Katalogi źródłowe są próbowane od najgłębszych. Błąd usunięcia katalogu jest
  logowany, bo zwykle oznacza pominięty plik; błąd usunięcia pliku kończy
  zadanie komunikatem, choć kopie już istnieją.
* Nie można przenieść zdalnego korzenia `/` ani lokalnego korzenia systemu
  plików — to zabezpieczenie przed skasowaniem całego drzewa po kopiowaniu.
* Anulowanie w trakcie sprzątania zostawia część źródeł, ale wszystkie kopie
  są już kompletne. Przenoszenie między dwiema lokalizacjami zdalnymi nadal
  nie jest obsługiwane.

## Operacje zdalne

Tworzenie katalogu, zmiana nazwy i usuwanie są dostępne z tych samych menu i
skrótów co dla plików lokalnych. `DialogHandler` rozpoznaje ścieżkę zdalną i
zamiast `FileManager` kolejkuje zadanie `TaskType.REMOTE_OPERATION`; lokalna
ścieżka nadal trafia do dotychczasowego kodu.

* **Nowy katalog** — `MKD` w bieżącym katalogu panelu; nazwa nie może być
  pusta, nie może zawierać `/` ani `\`.
* **Zmień nazwę** — `RNFR`/`RNTO` w tym samym katalogu i na tym samym
  połączeniu; nazwa docelowa nie może już istnieć.
* **Usuń** — okno potwierdzenia informuje, że operacja jest trwała, a katalogi
  są usuwane wraz z zawartością. `RemoteOperationManager` najpierw przechodzi
  drzewo, potem usuwa pliki i na końcu katalogi (`DELE`, następnie `RMD`).
  Anulowanie jest sprawdzane przed każdym elementem; częściowo wykonane
  usuwanie zostaje na serwerze i widać je po odświeżeniu.

Wszystkie trzy akcje wywołują `ensure_session()`, więc brak hasła jest
uzupełniany przed rozpoczęciem zadania. Operacje działają w wątku puli zadań,
raportują postęp i mogą być wstrzymane lub anulowane. Po sukcesie oba panele są
odświeżane. Korzeń zdalny (`/`) nie może być zmieniany ani usunięty.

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
  URL do systemu operacyjnego — otwieranie zdalnych plików lokalną aplikacją
  należy do kolejnego etapu.
* `go_up`, `go_home` i `go_root` poruszają się po ścieżce zdalnej i zatrzymują
  się na `/`.

## Ochrona operacji lokalnych

`ApplicationLogicHandler._remote_action_blocked()` sprawdza ścieżki aktywnego
panelu oraz — dla operacji dwupanelowych — panel nieaktywny. Gdy którakolwiek
ścieżka jest zdalna, operacja jest przerywana z komunikatem
„Ta operacja nie jest jeszcze obsługiwana dla plików zdalnych.”

Dotyczy to m.in. terminala, wyszukiwania, właściwości, tworzenia plików,
przenoszenia, archiwizacji, sum kontrolnych, rozmiaru katalogu, dowiązań,
ulubionych i synchronizacji. Dzięki temu `ftp://...` nigdy nie trafia do `os`,
`shutil` ani lokalnych wtyczek.

Kopiowanie i przenoszenie są wyjątkami: `copy_selected_item()` i
`move_selected_item()` nie są już blokowane, ale zamiast lokalnej wtyczki
uruchamiają `RemoteTransferManager`. Dzięki temu F5 i F6 obsługują oba
kierunki, a pozostałe operacje nadal nie trafiają do kodu lokalnego.

Tworzenie katalogu, zmiana nazwy i usuwanie również mają osobne gałęzie
zdalne (`RemoteOperationManager`). Ich lokalne odpowiedniki pozostają bez zmian,
a mieszane zaznaczenie lokalno-zdalne jest odrzucane z komunikatem.

## Ograniczenia etapu

* Brak przenoszenia między dwiema lokalizacjami zdalnymi (wymaga kopiowania i
  usunięcia źródła po obu stronach).
* Brak wznawiania przerwanego transferu i przenoszenia znaczników czasu.
* Brak SFTP (schemat jest zarezerwowany, ale nie ma providera).
* Magazyn haseł nie blokuje się automatycznie po bezczynności i nie ma
  integracji z systemowym keychainem (Windows Credential Manager, macOS
  Keychain, Linux Secret Service).
* Brak otwierania zdalnych plików w edytorze/podglądarce.
* Brak kosza, uprawnień i metadanych systemowych poza tym, co zwróci serwer.

## Testy

* `tests/unit/test_remote_paths.py` — składnia adresów, normalizacja, brak
  danych uwierzytelniających.
* `tests/unit/test_remote_profiles.py` — walidacja i zapis profili bez hasła.
* `tests/unit/test_remote_session.py` — współdzielenie sesji, zamykanie po
  błędzie logowania oraz integracja z magazynem haseł.
* `tests/unit/test_remote_vault.py` — szyfrowanie kopertowe, złe hasło główne,
  wykrywanie podmiany nagłówka i ciphertextu, świeże nonce, atomowy zapis,
  uprawnienia `0600`, zmiana hasła głównego, usuwanie i czyszczenie.
* `tests/unit/test_vault_password_dialog.py` — walidacja nowego hasła głównego,
  tryb zmiany hasła i pojedyncze pole przy odblokowywaniu.
* `tests/unit/test_vault_management_dialog.py` — tworzenie i odblokowywanie
  magazynu, lista profili bez haseł, usuwanie wpisu i całego magazynu oraz
  zmiana hasła głównego.
* `tests/unit/test_ftp_filesystem_plugin.py` — prawdziwy serwer FTP z
  `pyftpdlib` na pętli zwrotnej, `MLSD`, fallback `LIST`, UTF-8, złe hasło,
  pobieranie, wysyłanie, `MKD`/`RNFR`/`RMD`, anulowanie i odrzucenie zerwanego
  połączenia.
* `tests/unit/test_remote_transfer.py` — planowanie i wykonanie transferu przez
  prawdziwy serwer FTP: drzewa katalogów, nadpisywanie, pomijanie kolizji,
  brak plików tymczasowych, anulowanie przed pierwszym plikiem oraz
  przenoszenie z usuwaniem źródła i zachowaniem pominiętych plików.
* `tests/unit/test_remote_transfer_dialog.py` — typ zadania, kierunek, limit
  prędkości oraz tryb przenoszenia okna transferu.
* `tests/unit/test_remote_operations.py` — `MKD`, `RNFR`/`RNTO`, usuwanie pliku
  i całego drzewa, kolizje nazw, korzeń, anulowanie i utrata sesji przy błędzie
  logowania.
* `tests/unit/test_remote_view.py` — model, tło, brak pytania o hasło przy
  przywracaniu karty, synchroniczne `ensure_session()` przed transferem oraz
  użycie zapisanego hasła, pytanie o hasło głównego i fallback po odrzuceniu.
* `tests/unit/test_remote_panel_integration.py` — przełączanie panelu między
  widokiem lokalnym i zdalnym.
* `tests/unit/test_remote_connection_dialog.py` — profile, porty, brak sekretu
  w ustawieniach i opt-in zapisu hasła w magazynie.

`pyftpdlib` jest zależnością wyłącznie testową: jest w `flake.nix` i
`requirements-dev.txt`, ale nie w pakiecie aplikacji.
