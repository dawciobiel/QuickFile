# FTP/FTPS Client

## Cel

Wbudowana wtyczka `org.quickfile.ftp_filesystem` pozwala przeglądać katalogi
serwera FTP i FTPS w istniejących panelach QuickFile — bez osobnego okna
przeglądarki zdalnej. Docelowo ten sam mechanizm obsłuży SFTP.

Ten etap jest **tylko do odczytu**. Zdalny panel wyświetla katalogi i pliki;
kopiowanie, przenoszenie, usuwanie, zmiana nazw, archiwizacja i inne operacje
mutujące są odrzucane z przetłumaczonym komunikatem. Operacje zapisu oraz
SFTP są kolejnymi etapami opisanymi w TODO.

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
(`RemoteProfileStore`). **Hasło nigdy nie jest zapisywane.** W tym etapie żyje
ono wyłącznie w pamięci procesu, w obiekcie połączenia. Trwałe,
zaszyfrowane przechowywanie danych uwierzytelniających jest osobnym zadaniem
w TODO.

Przy starcie aplikacji przywrócone karty zdalne nie pytają od razu o hasło.
Pokazują wpis `..` i czekają na odświeżenie (F5), które wywołuje pytanie o
hasło. Zapobiega to blokowaniu startu serią modalnych okien.

## Dialog połączenia

`File → Remote Connection...` otwiera `RemoteConnectionDialog`:

* wybór zapisanego profilu lub nowego połączenia,
* nazwa, protokół, serwer, port, użytkownik, ścieżka startowa i hasło,
* lista protokołów pochodzi z załadowanych wtyczek `remote_filesystem`, więc
  nie proponuje protokołu, którego nie ma czym obsłużyć,
* zapis profilu można wyłączyć; hasło i tak nie jest zapisywane.

Po zaakceptowaniu host tworzy sesję i otwiera adres w aktywnym panelu.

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
* `RemoteFileSystem.home() -> str` — katalog startowy z profilu,
* `RemoteFileSystem.close()` — zwalnia połączenie i nie zgłasza błędu, gdy
  połączenie już zamknięto,
* `RemoteEntry` — `name`, `path`, `is_dir`, `size`, `modified`, `permissions`;
  pola są proste, więc przyszła wtyczka sandboxowana będzie mogła przesłać je
  przez IPC bez zmian,
* `RemoteAuthenticationError` — złe dane logowania lub odrzucony klucz hosta;
  menedżer sesji zamyka wtedy połączenie, aby następne odświeżenie zapytało o
  hasło ponownie.

## Zachowanie providera FTP/FTPS

`plugins/org.quickfile/ftp_filesystem/1.0.0/ftp_provider.py` używa `ftplib` ze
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
* Provider jest read-only: nie implementuje `STOR`, `DELE`, `RNFR`/`RNTO`,
  `MKD` ani `RMD`.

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

Dotyczy to m.in. terminala, wyszukiwania, właściwości, tworzenia plików i
katalogów, kopiowania, przenoszenia, usuwania, zmiany nazw, archiwizacji,
sum kontrolnych, rozmiaru katalogu, dowiązań, ulubionych i synchronizacji.
Dzięki temu `ftp://...` nigdy nie trafia do `os`, `shutil` ani lokalnych
wtyczek.

## Ograniczenia etapu

* Brak zapisu na serwer i pobierania plików.
* Brak SFTP (schemat jest zarezerwowany, ale nie ma providera).
* Hasła tylko w pamięci; brak trwałego magazynu zaszyfrowanego.
* Brak otwierania zdalnych plików w edytorze/podglądarce.
* Brak kosza, uprawnień i metadanych systemowych poza tym, co zwróci serwer.

## Testy

* `tests/unit/test_remote_paths.py` — składnia adresów, normalizacja, brak
  danych uwierzytelniających.
* `tests/unit/test_remote_profiles.py` — walidacja i zapis profili bez hasła.
* `tests/unit/test_remote_session.py` — współdzielenie sesji, zamykanie po
  błędzie logowania.
* `tests/unit/test_ftp_filesystem_plugin.py` — prawdziwy serwer FTP z
  `pyftpdlib` na pętli zwrotnej, `MLSD`, fallback `LIST`, UTF-8, złe hasło
  i odrzucenie zerwanego połączenia.
* `tests/unit/test_remote_view.py` — model, tło, brak pytania o hasło przy
  przywracaniu karty.
* `tests/unit/test_remote_panel_integration.py` — przełączanie panelu między
  widokiem lokalnym i zdalnym.
* `tests/unit/test_remote_connection_dialog.py` — profile, porty, brak sekretu
  w ustawieniach.

`pyftpdlib` jest zależnością wyłącznie testową: jest w `flake.nix` i
`requirements-dev.txt`, ale nie w pakiecie aplikacji.
