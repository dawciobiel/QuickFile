# Google Drive (Cloud Integration)

## Cel

Wbudowana wtyczka `org.quickfile.google_drive` 1.2.0 integruje QuickFile z
Google Drive jako **zdalny system plików** widoczny w istniejących panelach.
Etap 1 (0.21.140) obejmował autoryzację OAuth 2.0, listowanie katalogów i
pobieranie plików. Etap 2 (0.21.141) dodał wysyłanie plików (również wznawianie
od offsetu), kopiowanie zdalne, tworzenie katalogów i pustych plików, zmianę
nazwy/przenoszenie, usuwanie oraz ustawianie czasu modyfikacji. Etap 3
(0.21.142) obsługuje natywne dokumenty Google: Dokumenty, Arkusze, Prezentacje
i Rysunki są widoczne w panelach z rozszerzeniem eksportu i pobierane przez
`files.export` (DOCX, XLSX, PPTX i PNG).

Wtyczka używa zakresu `https://www.googleapis.com/auth/drive` i Google Drive
REST API v3. Profil uwierzytelniony jeszcze w wersji 1.0.0 ma zapisany token
tylko z zakresem `drive.readonly` i przy operacji zapisu otrzyma błąd
uprawnień; trzeba wtedy ponownie połączyć profil, aby zatwierdzić nowy zakres.
Provider rozpoznaje odpowiedź HTTP 403 o brakującym zakresie i zgłasza
`RemoteAuthenticationError` z prośbą o ponowne połączenie.

## Wymagania i konfiguracja

1. W Google Cloud Console utwórz projekt, włącz **Google Drive API** i utwórz
   aplikację OAuth typu **Desktop app**.
2. W QuickFile otwórz `File → Remote Connection...`, wybierz protokół
   `Google Drive (gdrive)` i kliknij `Plugin settings...`.
3. Wpisz **OAuth client ID** oraz **OAuth client secret** i zaakceptuj.
4. Nadaj profilowi nazwę (np. `Drive`), opcjonalnie ścieżkę startową i połącz
   się. QuickFile otworzy przeglądarkę z prośbą o zgodę; po zgodzie wrócisz do
   aplikacji. Opcjonalny checkbox `Remember authorization in the encrypted vault`
   zapisuje credential (access + refresh token) w zaszyfrowanym magazynie, żeby
   kolejne uruchomienia nie wymagały ponownej zgody.

`client_id` jest zwykłym ustawieniem publicznym i trafia do `settings.json` pod
`plugin_settings.org.quickfile.google_drive`. Pole `client_secret` ma w
`metadata.json` flagę `"secret": true`, więc host pokazuje je jako zamaskowane i
zapisuje wyłącznie w `RemotePasswordVault` (przestrzeń `plugin_secrets`, klucz
`org.quickfile.google_drive/client_secret`). **Sekret nigdy nie trafia do
`settings.json`** — nawet jeśli starsza wersja lub ręczna edycja zostawi tam
wartość, `RemoteSessionManager._configure_plugin()` ją odrzuci i użyje tylko
wartości z odblokowanego magazynu.

## Adres i profile

Adres ma postać `gdrive://<profil>/<ścieżka>`, np. `gdrive://Drive/Docs/raport.txt`.
Ścieżka jest nazwowa (POSIX, zawsze od `/`), a nazwy są rozwiązywane do
identyfikatorów Drive przez zapytania `files.list`.

Profile `gdrive` nie mają serwera, portu ani użytkownika: `normalize_profile()`
zeruje `host`, `port` i `username`, a `DEFAULT_PORTS["gdrive"] == 0`. Dialog
połączenia ukrywa pola hosta/portu/użytkownika/hasła i zamiast nich pokazuje
przycisk `Plugin settings...`. Nazwa profilu jest walidowana jak dla FTP/SFTP.

## Przepływ OAuth

`app/remote/oauth.py` implementuje Authorization Code + PKCE:

* losowy `code_verifier` i wyliczone `code_challenge` (S256), losowy `state`,
* nasłuch loopback na `127.0.0.1:<port efemeryczny>` i przekierowanie
  `http://127.0.0.1:<port>/`,
* otwarcie przeglądarki (`webbrowser.open`), walidacja `state` i błędów
  `error`/`error_description`, limit rozmiaru odpowiedzi tokenu (256 KiB),
* wymiana kodu i odświeżanie tokenu (`refresh_access_token`) z opcjonalnym
  `client_secret`; domyślny timeout autoryzacji to 300 s, a anulowanie przez
  `cancel_event` przerywa oczekiwanie.

`OAuthAuthorizationDialog` (`ui/remote_oauth_dialog.py`) uruchamia autoryzację
w wątku tła, dzięki czemu pętla zdarzeń Qt pozostaje responsywna. `Cancel` lub
zamknięcie okna ustawia zdarzenie anulowania. `authorize_remote_profile()`
przed startem przepływu odblokowuje magazyn, jeśli schemat wtyczki ma sekrety
(np. `client_secret`) i magazyn jeszcze nie jest otwarty (najpierw keychain,
potem pytanie o hasło główne).

Po uzyskaniu credentiala wtyczka zwraca JSON z `access_token`,
`refresh_token`, `token_type`, `scope`, `obtained_at` i opcjonalnie
`expires_at`. Host przekazuje go do `create_filesystem()` w pamięci i — gdy
użytkownik zaznaczył zapamiętanie — zapisuje w magazynie jako hasło profilu.

## Provider

`plugins/org.quickfile.google_drive/1.2.0/gdrive_provider.py`:

* `listdir()` — `files.list` z `q='<folder id>' in parents and trashed = false`,
  `pageSize=1000`, obsługa `nextPageToken` z ochroną przed powtórzonym
  tokenem, `supportsAllDrives=true` i `includeItemsFromAllDrives=true`.
  Katalogi są sortowane przed plikami, a wpisy o pustej nazwie, `.`/`..` lub
  zawierające `/` bądź `\` są pomijane. Natywne dokumenty Google otrzymują w
  panelu wirtualne rozszerzenie eksportu: Dokumenty `.docx`, Arkusze `.xlsx`,
  Prezentacje `.pptx`, a Rysunki `.png` (rozszerzenie jest zawsze doklejane,
  więc dokument nazwany w Drive `Raport.docx` pojawi się jako
  `Raport.docx.docx`). Pozostałe typy natywne (np. formularze, skrypty,
  skróty) zachowują oryginalną nazwę.
* Rozwiązywanie nazw ścieżek — `_resolve_folder_id()` pyta Drive o kolejne
  katalogi i cache'uje wyniki w pamięci sesji (cache jest czyszczony przez
  `close()`). Przy duplikatach nazw wybierany jest pierwszy pasujący wpis.
  `_lookup_entry()` najpierw szuka dokładnej nazwy, a gdy ścieżka kończy się
  rozszerzeniem eksportu, pyta także o natywny dokument o nazwie bez tego
  rozszerzenia i zgodnym typie MIME. Zapytania `files.list` i
  `files.create`/`files.update`/`files.delete` przekazują
  `supportsAllDrives=true`.
* `download_stream()`/`download_file()` — strumieniowe pobieranie plików
  binarnych przez `files.get?alt=media` fragmentami po 64 KiB, z postępem,
  checkpointami anulowania i wznawianiem od `offset` przez nagłówek HTTP
  `Range`. Natywne Dokumenty, Arkusze, Prezentacje i Rysunki są pobierane
  przez `files.export` z odpowiednim typem MIME (DOCX/XLSX/PPTX/PNG), a
  offset działa tak samo przez `Range` i pomijanie prefiksu, gdy Drive zwróci
  cały plik. Provider trzyma blokadę na czas pobierania.
* `upload_stream()`/`upload_file()` — wysyłanie przez sesję resumable
  (`uploadType=resumable`): nowy plik zaczyna `POST /upload/drive/v3/files` z
  metadanymi `name`/`parents`/`mimeType`, istniejący jest aktualizowany przez
  `PATCH /upload/drive/v3/files/{id}`. Fragmenty po 256 KiB są wysyłane jako
  `PUT` na adres sesji (`Content-Range`, bez nagłówka `Authorization`) z
  odpowiedzią `308` dla fragmentów pośrednich i `200`/`201` dla ostatniego.
  Provider raportuje postęp po każdym wysłanym fragmencie i wywołuje
  `checkpoint` przed każdym `PUT`. Dla `offset > 0` odczytuje istniejący
  prefiks pliku z Drive i dokleja wznawianą treść (dla `upload_file()` plik
  lokalny jest ustawiany na `offset`), więc semantyka odpowiada FTP/SFTP.
  Pusty plik kończy sesję żądaniem `Content-Range: bytes */0`.
* `copy_file()` — kopiowanie pliku w tym samym providerze bez dysku lokalnego:
  strumień źródła (`Range` dla offsetu) jest przekazywany do tej samej sesji
  resumable, z zachowaniem prefiksu istniejącego celu i postępem. Kopiowanie
  natywnego dokumentu eksportuje go do formatu Office/PNG i zapisuje jako plik
  binarny w miejscu docelowym.
* `mkdir()`/`create_file()` — `POST /drive/v3/files` z metadanymi katalogu
  (`mimeType` folderu) lub pustego pliku binarnego; nowy katalog trafia do
  cache. `rename()` — `PATCH /drive/v3/files/{id}` zmieniający `name`, a przy
  przenoszeniu między katalogami dodający `addParents`/`removeParents`;
  zmiana nazwy/przeniesienie katalogu czyści cache. Dla natywnego dokumentu
  nowa nazwa musi kończyć się jego rozszerzeniem eksportu (np. `.docx`), które
  jest zdejmowane przed zapisaniem `name` w Drive; brak rozszerzenia kończy
  się czytelnym błędem. `remove()` — `DELETE /drive/v3/files/{id}` (dla
  katalogu również czyści cache).
* `set_modified_time()` — best-effort `PATCH` pola `modifiedTime` w formacie
  RFC 3339 (UTC); nieprawidłowe lub niedodatnie wartości są ignorowane.
* Tokeny — przed żądaniem odświeża token, gdy brakuje go lub wygasł (z
  marginesem 60 s), a po odpowiedzi HTTP 401 wymusza odświeżenie i ponawia
  żądanie raz. Brak tokenu odświeżania lub błąd odświeżenia kończy się
  `RemoteAuthenticationError`.
* Błędy — 401 oraz 403 z komunikatem o brakującym zakresie dają
  `RemoteAuthenticationError`, pozostałe błędy HTTP, sieciowe i nieprawidłowe
  odpowiedzi JSON dają `RemoteFileSystemError` z czytelnym opisem.

## Magazyn sekretów wtyczek

`RemotePasswordVault` przechowuje oprócz haseł profili słownik
`plugin_secrets` (klucz `plugin_id/name`). Starsze pliki magazynu bez tego
pola otwierają się normalnie i są uzupełniane przy kolejnym zapisie;
`clear()` i zmiana hasła głównego zachowują spójność. `RemoteSessionManager`
udostępnia `plugin_secret_names()`, `saved_plugin_secret()`,
`remember_plugin_secret()` i `forget_plugin_secret()`. `settings.schema`
dopuszcza opcjonalne `"secret": true` (walidowane jako `bool`), a host renderuje
takie pola jako `QLineEdit.EchoMode.Password`. `CreateArchiveDialog` również
rozdziela opcje przez `split_secret_options()` i nie zapisuje sekretów do
`settings.json`.

## Ograniczenia

* Brak wsparcia dla dowiązań symbolicznych, uprawnień POSIX i właściciela/grupy
  (`create_symlink()`, `set_permissions()`, `set_ownership()` pozostają
  nieobsługiwane).
* Natywne dokumenty Google są tylko do odczytu w panelach: pobieranie i
  kopiowanie eksportuje je odpowiednio do `.docx`/`.xlsx`/`.pptx`/`.png`, ale
  nadpisanie takiego dokumentu uploadem jest odrzucane. Formularze, skrypty,
  skróty i inne nieobsługiwane typy natywne nie mają eksportu i kończą
  pobieranie czytelnym błędem.
* Ścieżki są rozwiązywane po nazwach, więc przy zdublowanych nazwach w tym
  samym katalogu używany jest pierwszy wynik.
* Przerwana sesja resumable nie jest zapisywana między uruchomieniami; plik
  docelowy powstaje dopiero po finalizacji. Wznowienie `offset > 0` działa,
  gdy istniejący plik (np. częściowy `.qfpart`) jest już widoczny w Drive.
* Google Drive pozwala na duplikaty nazw w jednym katalogu; QuickFile wykrywa
  kolizje przed operacjami i wybiera pierwszy pasujący wpis przy odczycie.

## Testy

* `tests/unit/test_remote_oauth.py` — PKCE, budowa URL, wymiana kodu,
  odświeżanie tokenu, błędy HTTP/sieci, walidacja `state`, anulowanie,
  timeout, limit odpowiedzi i otwarcie przeglądarki (HTTP mockowane).
* `tests/unit/test_google_drive_plugin.py` — kontrakt wtyczki, konfiguracja
  klienta, brak zapisu sekretu, autoryzacja i mapowanie błędów, listowanie z
  paginacją, rozwiązywanie i cache folderów, pobieranie z offsetem/Range,
  odświeżanie tokenu po 401, `download_file()` bez sieci, sesje resumable
  (fragmenty 256 KiB, `308`, pusty plik), aktualizacja istniejącego pliku,
  wznawianie od offsetu, `copy_file()`, wszystkie mutacje
  (`mkdir`/`create_file`/`rename`/`remove`/`set_modified_time`), odrzucanie
  katalogów i natywnych dokumentów, eksport Dokumentów/Arkuszy/Prezentacji/
  Rysunków z rozszerzeniami i offsetem, zmianę nazwy natywnego dokumentu,
  kopiowanie eksportu oraz 403 braku zakresu.
* `tests/unit/test_remote_oauth_dialog.py` — dialog postępu autoryzacji,
  anulowanie, raportowanie błędów i odblokowanie magazynu.
* `tests/unit/test_remote_connection_dialog.py` — ukrywanie pól OAuth, przycisk
  `Plugin settings...`, zapis publicznych opcji i sekretów w magazynie.
* `tests/unit/test_remote_session.py`, `tests/unit/test_remote_vault.py` —
  konfiguracja wtyczki, cykl życia sekretów wtyczek i zgodność starych sejfów.
* `tests/unit/test_dialog_handler.py`, `tests/unit/test_remote_view.py` —
  użycie zapisanego credentialu, autoryzacja w przeglądarce i anulowanie.
* `tests/unit/test_plugin_settings.py`,
  `tests/unit/test_plugin_settings_dialog.py`,
  `tests/unit/test_create_archive_dialog_settings.py` — walidacja
  `secret: true`, maskowanie pól i brak sekretów w `settings.json`.
* `tests/unit/test_remote_paths.py`, `tests/unit/test_remote_profiles.py`,
  `tests/unit/test_translations.py` — schemat `gdrive`, profile OAuth i
  kompletność tłumaczeń.

`docs/architecture/plugins/plugins.md` opisuje ogólny kontrakt
`RemoteFileSystemPlugin` i pole `secret` w `settings.schema`.
