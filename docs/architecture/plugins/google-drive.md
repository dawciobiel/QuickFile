# Google Drive (Cloud Integration)

## Cel

Wbudowana wtyczka `org.quickfile.google_drive` 1.16.0 integruje QuickFile z
Google Drive jako **zdalny system plików** widoczny w istniejących panelach.
Etap 1 (0.21.140) obejmował autoryzację OAuth 2.0, listowanie katalogów i
pobieranie plików. Etap 2 (0.21.141) dodał wysyłanie plików (również wznawianie
od offsetu), kopiowanie zdalne, tworzenie katalogów i pustych plików, zmianę
nazwy/przenoszenie, usuwanie oraz ustawianie czasu modyfikacji. Etap 3
(0.21.142) obsługuje natywne dokumenty Google: Dokumenty, Arkusze, Prezentacje
i Rysunki są widoczne w panelach z rozszerzeniem eksportu i pobierane przez
`files.export` (DOCX, XLSX, PPTX i PNG). Etap 4 (0.21.143) dodał obsługę
Shared Drives (wybór dysku współdzielonego przez `shared_drive_id` profilu),
skróty Google Drive mapowane na dowiązania symboliczne QuickFile (w tym
tworzenie skrótów przez `create_symlink()`) oraz ponawianie żądań przy HTTP 429
i 5xx z wykładniczym backoffem i obsługą `Retry-After`. Etap 5 (0.21.144)
pobiera dostępne dyski współdzielone przez `drives.list` i pozwala wybrać je z
listy w dialogu połączenia (`Load Shared Drives...`), zachowując możliwość
ręcznego wpisania identyfikatora i wyboru `My Drive`. Etap 6 (0.21.145)
dodaje udostępnianie plików i katalogów: okno `Share...` (`Operations → Share...`)
oraz metody `list_permissions()`/`create_permission()`/`update_permission()`/
`delete_permission()` na `RemoteFileSystem` i w providerze Google Drive
(Drive permissions API: użytkownicy, grupy, domena i link, role
`reader`/`commenter`/`writer`/`owner`, powiadomienia e-mail i
`allowFileDiscovery`). Etap 7 (0.21.146) dodaje import wysyłanych plików do
natywnych Dokumentów, Arkuszy, Prezentacji i Rysunków Google (opcja
`convert_uploads` w ustawieniach wtyczki) oraz nadpisywanie istniejących
natywnych dokumentów Google przez import tego samego formatu eksportu. Etap 8
(0.21.147) ujednolica rozwiązywanie duplikatów nazw w jednym katalogu Drive:
listing zwija duplikaty do jednego kanonicznego wpisu, a odczyt, mutacje,
foldery i skróty wybierają ten sam wpis w deterministycznej kolejności
(najpierw surowa nazwa Drive zgodna z nazwą wyświetlaną, potem najnowszy
`modifiedTime`, na końcu identyfikator pliku). Etap 9 (0.21.148) dodaje
kopiowanie linku udostępniania: metoda `RemoteFileSystem.get_share_link()`
zwraca link `webViewLink` z Drive, a okno `Share...` pokazuje go w polu
„Sharing link:” i kopiuje do schowka przyciskiem `Copy Link`. Etap 10
(0.21.149) dodaje konfigurowalne formaty eksportu natywnych dokumentów
(`document_export_format`, `spreadsheet_export_format`,
`presentation_export_format`, `drawing_export_format`): wybrany format określa
wirtualne rozszerzenie w panelach, typ MIME żądania `files.export`, wymagane
rozszerzenie przy zmianie nazwy i walidację nadpisywania przez upload, a
domyślnie pozostają `.docx`, `.xlsx`, `.pptx` i `.png`. Etap 11 (0.21.150)
dodaje kosz Google Drive: miękkie przenoszenie wpisów przez `trashed=true`,
przeglądanie zawartości kosza, przywracanie oraz trwałe usuwanie z kosza.
Etap 12 (0.21.151) dodaje opróżnianie kosza: metodę `empty_trash()` w
kontrakcie, implementację `files.emptyTrash` w providerze Drive (z `driveId`
dla Shared Drive) oraz przycisk `Empty Trash` w oknie kosza z potwierdzeniem.
Etap 13 (0.21.152) dodaje model capabilities dla providerów zdalnych
(`remote.trash`, `remote.search`, `remote.checksum`), wyszukiwanie po stronie
Drive przez zapytania `files.list` z fallbackiem hosta do skanowania drzewa
oraz sumy kontrolne z metadanych Drive (`md5`, `sha1`, `sha256`) bez pobierania
plików; brakujące algorytmy (np. `crc32` i natywne dokumenty Google) host nadal
liczy strumieniowo. Etap 14 (0.21.153) dodaje informacje o koncie i limicie
oraz odwoływanie tokenu OAuth: `Capability` rozszerza słownik o
`remote.account_info` i `remote.revoke`, wtyczka 1.13.0 implementuje
`about.get` (e-mail, nazwa, identyfikator, limit i zużycie miejsca) oraz
`revoke_authorization()` przez endpoint odwołania Google, a host udostępnia
przycisk `Account Info...` w dialogu połączenia i odwołuje token przy
usuwaniu zapisanego połączenia z magazynu. Etap 15 (0.21.154) dodaje trwałe
wznawianie uploadów i historię wersji Drive: `Capability` rozszerza słownik o
`remote.resumable_upload` i `remote.versions`, a kontrakt `RemoteFileSystem` —
o typ `RemoteUploadSession`, parametr `session` w `upload_file()`/
`upload_stream()` oraz typ `RemoteRevision` i metody `list_revisions()`,
`download_revision()` i `restore_revision()`. Host zapisuje URI sesji
resumable, potwierdzony offset i bezpieczne metadane w osobnym pliku
`~/.config/QuickFile/remote_uploads.json` (atomowy zapis z uprawnieniami
`0600`, bez sekretów i bez `settings.json`), a `TaskQueueManager` odtwarza
przerwane uploady po starcie i wznawia je, gdy wymagane połączenie zostanie
otwarte. Wtyczka 1.14.0 wznawia sesję Drive po `Content-Range: bytes */total`
(z fallbackiem nowej sesji po wygaśnięciu), a okno `Operations → Version
History...` pozwala przeglądać, pobierać i przywracać wersje plików Drive.
Etap 16 (0.21.155) dodaje wirtualne widoki Drive i wykrywanie zmian:
`Capability.REMOTE_CHANGES` (`remote.changes`) oraz metody kontraktu
`changes_token()` i `list_changes(token, checkpoint)`; wtyczka 1.15.0
udostępnia ścieżki `/Starred`, `/Recent` i `/Shared with me` (tylko do odczytu)
oraz odpytuje Drive Changes API, a host w `RemoteChangesMonitor` cyklicznie
odświeża panele połączone ze zmienionymi ścieżkami. Etap 17 (0.21.156)
rozszerza udostępnianie i zarządzanie Shared Drives: `Capability` dodaje
`remote.shared_drives`, a `RemotePermission` pola `expiration_time`,
`inherited` i `inherited_from`; kontrakt `RemoteFileSystem` zyskuje
`transfer_ownership()`, `list_shared_drives()`, `create_shared_drive()`,
`rename_shared_drive()`, `delete_shared_drive()` oraz
`list_shared_drive_permissions()`, `create_shared_drive_permission()`,
`update_shared_drive_permission()` i `delete_shared_drive_permission()`.
Wtyczka 1.16.0 obsługuje wygasające uprawnienia, dziedziczenie z Drive,
przenoszenie własności, role Shared Drive (`organizer`, `fileorganizer`) oraz
tworzenie, zmianę nazwy i usuwanie Shared Drives. Dialog połączenia dodaje
`Manage Shared Drives...` otwierający `SharedDrivesDialog`, a okno `Share...`
obsługuje wygaśnięcie, dziedziczenie, transfer własności i tryb członków
Shared Drive.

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
5. Aby otworzyć dysk współdzielony (Shared Drive), kliknij
   `Load Shared Drives...` i wybierz dysk z listy (`My Drive` oznacza brak
   dysku współdzielonego) albo wpisz jego identyfikator w polu `Shared Drive ID:`
   (widocznym tylko dla protokołu Google Drive). Puste pole oznacza `My Drive`.
   Identyfikator nie może zawierać spacji ani ukośników i jest zapisywany w
   profilu jako `shared_drive_id`.

`client_id` jest zwykłym ustawieniem publicznym i trafia do `settings.json` pod
`plugin_settings.org.quickfile.google_drive`. Pole `client_secret` ma w
`metadata.json` flagę `"secret": true`, więc host pokazuje je jako zamaskowane i
zapisuje wyłącznie w `RemotePasswordVault` (przestrzeń `plugin_secrets`, klucz
`org.quickfile.google_drive/client_secret`). **Sekret nigdy nie trafia do
`settings.json`** — nawet jeśli starsza wersja lub ręczna edycja zostawi tam
wartość, `RemoteSessionManager._configure_plugin()` ją odrzuci i użyje tylko
wartości z odblokowanego magazynu. Opcjonalne ustawienie `convert_uploads`
(boolean, domyślnie wyłączone) włącza import nowych wysyłanych plików
`.docx`/`.xlsx`/`.pptx`/`.png` do odpowiednio Dokumentów, Arkuszy, Prezentacji i
Rysunków Google; jest to zwykłe ustawienie publiczne zapisywane w
`settings.json`. Cztery ustawienia typu `enum` wybierają format eksportu
natywnych typów (zapisywane w `settings.json`):
`document_export_format` (`docx`/`pdf`/`odt`/`rtf`/`txt`, domyślnie `docx`),
`spreadsheet_export_format` (`xlsx`/`pdf`/`ods`/`csv`/`tsv`, domyślnie
`xlsx`), `presentation_export_format` (`pptx`/`pdf`/`odp`/`txt`/`png`,
domyślnie `pptx`) i `drawing_export_format` (`png`/`jpg`/`pdf`/`svg`,
domyślnie `png`). Wybrany format zmienia wirtualne rozszerzenie nazwy w
panelu, MIME eksportu, wymagane rozszerzenie przy zmianie nazwy oraz
rozwiązywanie ścieżki; gdy kilka typów natywnych ma to samo rozszerzenie
(np. Dokumenty i Arkusze ustawione na `.pdf`), wyszukiwanie pobiera wpisy
wszystkich pasujących typów i wybiera kanoniczny według reguły duplikatów.
Formaty eksportu spoza tabeli importu (`.docx`/`.xlsx`/`.pptx`/`.png`) służą
tylko do pobierania, kopiowania i zmiany nazwy — nadpisanie nimi istniejącego
dokumentu natywnego jest odrzucane czytelnym błędem.

## Adres i profile

Adres ma postać `gdrive://<profil>/<ścieżka>`, np. `gdrive://Drive/Docs/raport.txt`.
Ścieżka jest nazwowa (POSIX, zawsze od `/`), a nazwy są rozwiązywane do
identyfikatorów Drive przez zapytania `files.list`.

Profile `gdrive` nie mają serwera, portu ani użytkownika: `normalize_profile()`
zeruje `host`, `port` i `username`, a `DEFAULT_PORTS["gdrive"] == 0`. Dialog
połączenia ukrywa pola hosta/portu/użytkownika/hasła i zamiast nich pokazuje
przycisk `Plugin settings...` oraz pole `Shared Drive ID:` z przyciskiem
`Load Shared Drives...` (tylko dla `gdrive`). Puste pole wybiera `My Drive`;
niepuste jest przycinane i walidowane (tylko profile Google Drive, bez spacji
i ukośników), a przełączenie profilu na FTP/SFTP usuwa tę wartość. Nazwa
profilu jest walidowana jak dla FTP/SFTP.

Przycisk `Load Shared Drives...` używa zapisanego credentialu profilu z
magazynu (w razie potrzeby pytając o hasło główne albo keychain), a gdy go
brak — uruchamia autoryzację w przeglądarce. Świeżo uzyskany credential jest
zapamiętywany w dialogu na czas jego otwarcia, więc ponowne wczytanie listy
ani połączenie nie wymaga drugiej autoryzacji. Lista jest pobierana przez
metodę `list_shared_drives()` wtyczki (skonfigurowanej przez
`RemoteSessionManager.configured_plugin()`, z sekretami z odblokowanego
magazynu) i pokazywana w `QInputDialog`; pierwsza pozycja `My Drive` czyści
`shared_drive_id`, a wybranie dysku wpisuje jego identyfikator. Ręczne wpisanie
identyfikatora pozostaje dostępne; błąd pobierania listy jest pokazywany w
oknie ostrzeżenia i nie zmienia bieżącej wartości pola.

Przycisk `Account Info...` (widoczny tylko dla protokołu Google Drive i
połączenia OAuth) używa zapisanego credentialu (w razie potrzeby odblokowując
magazyn albo uruchamiając autoryzację w przeglądarce) i wyświetla e-mail,
nazwę konta, wykorzystanie miejsca oraz — gdy Drive je raportuje — wykorzystanie
dysku i kosza. Provider jest tworzony tylko na czas zapytania `about.get` i
zamykany w `finally`; brak pola limitu jest pokazywany jako brak limitu, a
błąd zapytania kończy się oknem ostrzeżenia bez zapisywania profilu.

## Przepływ OAuth

`app/remote/oauth.py` implementuje Authorization Code + PKCE:

* losowy `code_verifier` i wyliczone `code_challenge` (S256), losowy `state`,
* nasłuch loopback na `127.0.0.1:<port efemeryczny>` i przekierowanie
  `http://127.0.0.1:<port>/`,
* otwarcie przeglądarki (`webbrowser.open`), walidacja `state` i błędów
  `error`/`error_description`, limit rozmiaru odpowiedzi tokenu (256 KiB),
* wymiana kodu i odświeżanie tokenu (`refresh_access_token`) z opcjonalnym
  `client_secret`; domyślny timeout autoryzacji to 300 s, a anulowanie przez
  `cancel_event` przerywa oczekiwanie,
* odwoływanie tokenu (`revoke_token()`): `POST` z formularzem `token` na
  endpoint odwołania (dla Google `https://oauth2.googleapis.com/revoke`),
  obsługa błędów HTTP, sieci i odczytu odpowiedzi jako `OAuthError`.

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
Jeśli dialog pobrał listę dysków współdzielonych i zwrócił credential w
`get_connection()`, `DialogHandler` używa go bez ponownej autoryzacji zamiast
odczytywać zapis z magazynu.

Usunięcie pojedynczego wpisu w `Options → Manage Saved Passwords...` najpierw
kasuje lokalny wpis magazynu, a następnie przez
`RemoteSessionManager.remove_saved_credential()` tworzy tymczasowego providera
i wywołuje `revoke_authorization()` (dla Google preferowany jest refresh token,
a w jego braku access token). Błąd odwołania nie przywraca lokalnego wpisu:
użytkownik widzi ostrzeżenie z przyczyną, a magazyn pozostaje bez usuniętego
poświadczenia. Usunięcie odblokowanego magazynu również próbuje odwołać
wszystkie zapisane tokeny OAuth; błędy są wtedy logowane, a samo usunięcie
pliku magazynu zawsze się udaje.

## Provider

`plugins/org.quickfile.google_drive/1.16.0/gdrive_provider.py`:

* `listdir()` — `files.list` z `q='<folder id>' in parents and trashed = false`,
  `pageSize=1000`, obsługa `nextPageToken` z ochroną przed powtórzonym
  tokenem, `supportsAllDrives=true` i `includeItemsFromAllDrives=true`.
  Zapytanie pobiera również `shortcutDetails(targetId, targetMimeType)`.
  Katalogi są sortowane przed plikami, a wpisy o pustej nazwie, `.`/`..` lub
  zawierające `/` bądź `\` są pomijane. Natywne dokumenty Google otrzymują w
  panelu wirtualne rozszerzenie skonfigurowanego eksportu: domyślnie Dokumenty
  `.docx`, Arkusze `.xlsx`, Prezentacje `.pptx`, a Rysunki `.png`; inne
  rozszerzenia wynikają z `*_export_format` w ustawieniach wtyczki
  (`.pdf`, `.odt`, `.csv`, `.svg` itd.). Rozszerzenie jest zawsze doklejane,
  więc dokument nazwany w Drive `Raport.docx` pojawi się jako
  `Raport.docx.docx`. Pozostałe typy natywne (np. formularze, skrypty)
  zachowują oryginalną nazwę.
* Skróty Google Drive (`application/vnd.google-apps.shortcut`) są zwracane
  jako `RemoteEntry` z `is_symlink=True`. Provider pobiera metadane celu
  (`shortcutDetails`), buduje jego ścieżkę QuickFile (z rozszerzeniem eksportu
  dla natywnych dokumentów) i zapisuje ją w `link_target`. `is_dir` wynika z
  typu MIME celu, a rozmiar z metadanych celu. Skróty bez celu, z usuniętym
  celem, zapętlone lub wskazujące poza aktywny korzeń (np. `My Drive` w
  profilu Shared Drive) dostają `is_broken_symlink=True`, `link_target=""` i
  `is_dir=False`. Wejście w katalog przez skrót (`_resolve_folder_id()` /
  `_find_folder_shortcut()`) oraz pobieranie/kopiowanie pliku przez skrót
  (`_resolve_download_target()`) podążają za celem. Nadpisanie skrótu uploadem
  jest odrzucane czytelnym błędem.
* Shared Drives — gdy profil ma `shared_drive_id`, provider używa tego
  identyfikatora jako korzenia zamiast `root` (nie wykonuje `files/root`), a
  zapytania `files.list` wysyła z `corpora=drive`, `driveId=<id>`,
  `supportsAllDrives=true` i `includeItemsFromAllDrives=true`. Operacje
  tworzenia, zmiany i usuwania nadal przekazują `supportsAllDrives=true`, a
  cache korzenia po `close()` wraca do identyfikatora dysku współdzielonego.
* `list_shared_drives()` — pobiera dostępne dyski współdzielone przez
  `GET /drive/v3/drives` z `pageSize=100` i
  `fields=nextPageToken, drives(id, name)`, z paginacją `pageToken` i ochroną
  przed powtórzonym tokenem. Puste lub zduplikowane identyfikatory oraz wpisy
  niebędące obiektami są pomijane, nazwa bez wartości przyjmuje identyfikator,
  a wynik jest sortowany alfabetycznie (bez rozróżniania wielkości liter).
  Wtyczka udostępnia `list_shared_drives(credential)`, które tworzy tymczasowy
  provider z tym samym `client_id`/`client_secret`, pobiera listę i zamyka go
  również przy błędzie. Zapytanie korzysta z typowego odświeżania tokenu po
  401, mapowania 403 braku zakresu i ponawiania 429/5xx.
* Rozwiązywanie nazw ścieżek — `_resolve_folder_id()` pyta Drive o kolejne
  katalogi i cache'uje wyniki w pamięci sesji (cache jest czyszczony przez
  `close()`). Przy duplikatach nazw wybierany jest pierwszy pasujący wpis.
  `_lookup_entry()` najpierw szuka dokładnej nazwy, a gdy ścieżka kończy się
  rozszerzeniem eksportu, pyta także o natywny dokument o nazwie bez tego
  rozszerzenia i zgodnym typie MIME. Zapytania `files.list` i
  `files.create`/`files.update`/`files.delete` przekazują
  `supportsAllDrives=true`. Przy duplikatach nazw w tym samym katalogu
  (dopuszczalnych w Drive) listing zwija wpisy o tej samej nazwie
  wyświetlanej do jednego kanonicznego wpisu, a zapytania folderów i plików
  pobierają wszystkie strony `files.list` i wybierają ten sam wpis według
  kolejności: surowa nazwa Drive równa nazwie wyświetlanej (zwykły plik przed
  natywnym dokumentem z doklejonym rozszerzeniem), najnowszy `modifiedTime`
  (brak daty traktowany jest jak najstarszy), a przy remisie mniejszy
  identyfikator pliku. Dzięki temu `listdir()`, `_lookup_entry()`,
  `_resolve_folder_id()` i wybór celu skrótu folderowego są spójne, a operacje
  `remove()`/`rename()` działają na wpisie widocznym w panelu; po usunięciu lub
  zmianie nazwy kanonicznego wpisu odsłania się kolejny duplikat o tej samej
  nazwie.
* `download_stream()`/`download_file()` — strumieniowe pobieranie plików
  binarnych przez `files.get?alt=media` fragmentami po 64 KiB, z postępem,
  checkpointami anulowania i wznawianiem od `offset` przez nagłówek HTTP
  `Range`. Natywne Dokumenty, Arkusze, Prezentacje i Rysunki są pobierane
  przez `files.export` z typem MIME wybranym w `*_export_format` (domyślnie
  DOCX/XLSX/PPTX/PNG), a offset działa tak samo przez `Range` i pomijanie
  prefiksu, gdy Drive zwróci cały plik. Provider trzyma blokadę na czas
  pobierania.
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
  Gdy host przekazuje `session` (`RemoteUploadSession`), provider zapisuje w
  niej `uri` utworzonej sesji oraz `offset` potwierdzony przez serwer po
  każdym fragmencie, a przy wznowieniu najpierw sprawdza status zapisanej
  sesji przez `PUT` z `Content-Range: bytes */total` i pustym ciałem: `308` z
  nagłówkiem `Range` wyznacza potwierdzony prefiks (walidowany względem
  rozmiaru pliku), `200`/`201` oznacza już zakończony upload, a `404`/`410`
  unieważnia sesję i uruchamia nową od początku. Metadane sesji zawierają
  rozmiar całkowity i ścieżkę celu, nigdy credentiale.
* `copy_file()` — kopiowanie pliku w tym samym providerze bez dysku lokalnego:
  strumień źródła (`Range` dla offsetu) jest przekazywany do tej samej sesji
  resumable, z zachowaniem prefiksu istniejącego celu i postępem. Kopiowanie
  natywnego dokumentu eksportuje go do formatu Office/PNG i zapisuje jako plik
  binarny w miejscu docelowym.
* `mkdir()`/`create_file()` — `POST /drive/v3/files` z metadanymi katalogu
  (`mimeType` folderu) lub pustego pliku binarnego; nowy katalog trafia do
  cache. Te żądania tworzące nie są ponawiane automatycznie, żeby nie
  utworzyć duplikatu po niejednoznacznym błędzie. `rename()` —
  `PATCH /drive/v3/files/{id}` zmieniający `name`, a przy przenoszeniu między
  katalogami dodający `addParents`/`removeParents`; zmiana nazwy/przeniesienie
  katalogu lub skrótu czyści cache katalogów. Dla natywnego dokumentu nowa
  nazwa musi kończyć się skonfigurowanym rozszerzeniem eksportu (np. `.docx`
  lub `.pdf`), które jest zdejmowane przed zapisaniem `name` w Drive; brak
  rozszerzenia kończy się czytelnym błędem. `remove()` — `DELETE
  /drive/v3/files/{id}` (dla katalogu również czyści cache).
* `create_symlink()` — tworzy skrót Google Drive (`mimeType:
  application/vnd.google-apps.shortcut`) wskazujący istniejący plik lub
  katalog w tym samym providerze. Cel względny jest rozwiązywany względem
  katalogu linku, a ścieżka celu może wskazywać natywny dokument z
  rozszerzeniem eksportu (np. `/Docs/Plan.docx` → `targetId` dokumentu
  `Plan`). Skrót do innego skrótu jest sprowadzany do jego celu. Brak celu,
  pusty cel lub próba utworzenia linku w korzeniu kończą się
  `RemoteFileSystemError`; `POST` tworzący skrót nie jest ponawiany.
* `set_modified_time()` — best-effort `PATCH` pola `modifiedTime` w formacie
  RFC 3339 (UTC); nieprawidłowe lub niedodatnie wartości są ignorowane.
* Wirtualne widoki — specjalne ścieżki `/Starred` (`starred = true and
  trashed = false`), `/Recent` (`trashed = false`, `orderBy=modifiedTime desc`,
  limit 100 wpisów) i `/Shared with me` (`sharedWithMe = true and trashed =
  false`) są listowane bezpośrednio w korzeniu profilu i nie pojawiają się
  jako dodatkowe wpisy na liście `/`. Wyniki używają paginacji `files.list` z
  ochroną przed powtórzonym tokenem, zwijają duplikaty nazw kanonicznie i
  oznaczają skróty/natywne dokumenty jak zwykły katalog. Wejście w podkatalog
  widoku (`/Starred/Docs`) oraz pobieranie/kopiowanie pliku z widoku działają
  przez normalne rozwiązanie wpisu. Wszystkie ścieżki widoków i ich
  podkatalogi są tylko do odczytu: mutacje (`mkdir`, `create_file`, `upload*`,
  `remove`, `trash`, `rename`, `create_symlink` jako cel, zmiana czasu,
  uprawnienia i przywracanie wersji) kończą się `RemoteFileSystemError` z
  komunikatem o widoku tylko do odczytu. Korzeń nadal pokazuje zwykłe wpisy
  Drive, a nazwy widoków są zarezerwowane dla tych ścieżek.
* Zmiany Drive (Changes API) — `changes_token()` pobiera
  `GET /drive/v3/changes/startPageToken` (`supportsAllDrives=true`, a dla
  Shared Drive `driveId`), a `list_changes(token, checkpoint)` stronicuje
  `GET /drive/v3/changes` (`pageToken`, `pageSize=1000`, `fields` z
  `nextPageToken`, `newStartPageToken` i zmianami plików, `supportsAllDrives=true`,
  `includeItemsFromAllDrives=true`, `driveId` dla Shared Drive). Dla każdej
  zmiany provider buduje ścieżki QuickFile z rodziców (odczytując brakujące
  metadane folderów), a przy usunięciu, opróżnieniu kosza, zmianie na poziomie
  drive lub nieznanym rodzicu zwraca `/`. Do ścieżek zwykłych dołącza
  `/Starred`, `/Recent` i `/Shared with me`, żeby odświeżać także widoki
  wirtualne. `checkpoint` jest wywoływany przed każdą stroną i zmianą;
  powtórzony token strony lub brak nowego tokenu kończy się błędem.
* Capabilities — `capabilities()` deklaruje `remote.trash`, `remote.search`,
  `remote.checksum`, `remote.account_info`, `remote.revoke`,
  `remote.resumable_upload`, `remote.versions` i `remote.changes` (stałe
  `Capability.REMOTE_TRASH`, `REMOTE_SEARCH`, `REMOTE_CHECKSUM`,
  `REMOTE_ACCOUNT_INFO`, `REMOTE_REVOKE`, `REMOTE_RESUMABLE_UPLOAD`,
  `REMOTE_VERSIONS`, `REMOTE_CHANGES`), a `supports_trash()` zwraca `True` jako
  zgodność dla starszych odbiorców. Dzięki temu host wybiera kosz,
  wyszukiwanie providera, metadane sum kontrolnych, informacje o koncie,
  odwoływanie autoryzacji, trwałe sesje uploadu, historię wersji i
  odświeżanie zmian bez sprawdzania pojedynczych metod `supports_*`.
* Informacje o koncie — `account_info()` wysyła `GET /drive/v3/about` z
  `fields=user(emailAddress, displayName, permissionId),
  storageQuota(limit, usage, usageInDrive, usageInDriveTrash)` i zwraca
  `RemoteAccountInfo`; brak `limit` oznacza brak limitu, a nieprawidłowe lub
  ujemne liczby są bezpiecznie zerowane. Odpowiedź bez obiektów `user` i
  `storageQuota` jest odrzucana jako nieprawidłowa.
* Odwoływanie autoryzacji — `revoke_authorization()` wysyła
  `POST https://oauth2.googleapis.com/revoke` z formularzem `token`
  (refresh token, a gdy go brak — access token), bez nagłówka `Authorization`.
  Po potwierdzeniu czyści tokeny w pamięci providera; błąd sieci lub HTTP,
  brak tokenu albo nieudane odwołanie zgłaszają `RemoteFileSystemError`.
* Wyszukiwanie providera — `search(path, options, checkpoint)` używa
  `files.list` z `q=trashed = false and mimeType != folder`, zawężonym
  Literałem wzorca (`name contains '<najdłuższy literalny fragment>'`); dla
  wzorca zaczynającego się od kropki (np. rozszerzenia eksportu) dopuszcza
  również natywne dokumenty Google przez `mimeType contains
  'application/vnd.google-apps.'`. Wyniki są paginowane przez
  `_query_all_files()` z ochroną przed powtórzonym tokenem, a każda ścieżka
  jest budowana z identyfikatorów rodziców do aktywnego korzenia (My Drive lub
  Shared Drive). Provider filtruje katalog startowy, nazwę wyświetlaną
  (w tym rozszerzenia natywnych dokumentów), wielkość liter, rozszerzenia,
  pliki ukryte i wykluczenia, zwija duplikaty kanonicznym wyborem i pomija
  katalogi oraz skróty katalogowe. Skróty plikowe są rozwiązywane do celu
  (rozmiar i `link_target`), a uszkodzone pozostają oznaczone. Zapytanie Drive
  jest tylko zgrubnym filtrem — host ponownie sprawdza każdy wpis i emituje
  `item_found`; przy braku capability host skanuje drzewo przez `listdir()`.
* Sumy kontrolne z metadanych — `checksums(path, algorithms)` rozwiązuje plik
  (w tym przez skrót), odrzuca korzeń i dla natywnych dokumentów Google
  zwraca pusty słownik (są dostępne tylko po eksporcie). Dla plików binarnych
  pobiera `GET /drive/v3/files/{id}?fields=id,mimeType,md5Checksum,
  sha1Checksum,sha256Checksum&supportsAllDrives=true` bez żądania
  `alt=media`, zwraca żądane algorytmy (`md5`, `sha1`, `sha256`) i pomija
  niedostępne lub puste pola. `crc32` nie występuje w metadanych Drive, więc
  host liczy go strumieniowo; nieznane algorytmy są ignorowane bez żądania
  sieciowego.
* Kosz — `supports_trash()` zwraca `True`, a kontrakt `RemoteFileSystem`
  udostępnia `trash(path, is_dir=False)`, `list_trash()`,
  `restore_from_trash(id)`, `delete_from_trash(id)` i `empty_trash()` oraz typ
  `RemoteTrashEntry` (`id`, `name`, `is_dir`, `size`, `modified`,
  `modified_epoch`). `trash()` odrzuca korzeń i wykonuje `PATCH
  /drive/v3/files/{id}?supportsAllDrives=true` z `{"trashed": true}` bez
  rekurencji (Drive przenosi całe drzewo katalogu), a po sukcesie czyści cache
  plików i katalogów. `list_trash()` pobiera wszystkie strony `files.list` z
  `q=trashed = true`, polami `id, name, mimeType, size, modifiedTime, parents,
  shortcutDetails(targetMimeType)` i wymusza `supportsAllDrives=true`/
  `includeItemsFromAllDrives=true` (dla Shared Drive również
  `corpora=drive`/`driveId`). Ukrywa wpisy niejawnie usunięte wraz z
  usuniętym rodzicem (rodzic obecny na liście kosza), pomija niebezpieczne
  nazwy, oznacza katalogi i skróty katalogowe, nadaje natywnym dokumentom
  rozszerzenie eksportu i sortuje katalogi przed plikami, a następnie
  alfabetycznie z remisem po identyfikatorze. `restore_from_trash()` wykonuje
  `PATCH` z `{"trashed": false}`, a `delete_from_trash()` `DELETE
  /drive/v3/files/{id}` (oba z `supportsAllDrives=true`), odrzucają puste
  identyfikatory i czyszczą cache. `empty_trash()` wykonuje `DELETE
  /drive/v3/files/trash` (dla profilu Shared Drive z parametrem `driveId`),
  czyści cache plików i katalogów i nie wymaga listowania kosza.
* Historia wersji — `list_revisions(path, ...)` pobiera wszystkie strony
  `GET /drive/v3/files/{id}/revisions` (`pageSize=1000`, paginacja
  `pageToken` z ochroną przed powtórzeniem, `supportsAllDrives=true`) i
  zwraca `RemoteRevision` posortowane od najnowszej, z polami `id`,
  `modified`, `modified_epoch`, `size`, `author` (nazwa lub e-mail
  użytkownika), `mime_type` i `keep_forever`. `download_revision(path, id,
  writable, progress, checkpoint)` strumieniuje zawartość wersji przez
  `GET /drive/v3/files/{id}/revisions/{revisionId}?alt=media`, a
  `restore_revision(path, id, progress, checkpoint)` pobiera tę zawartość i
  wysyła ją jako nowy upload istniejącego pliku (sesja resumable `PATCH
  /upload/drive/v3/files/{id}`), dzięki czemu poprzednia wersja staje się
  bieżąca bez utraty historii. Metody wymagają niepustego identyfikatora
  wersji przed żądaniem sieciowym, odrzucają natywne dokumenty Google (brak
  surowej treści wersji) i skróty (nie modyfikują celu przez skrót).
* Okno `Version History...` (`ui/remote_versions_dialog.py`) jest otwierane z
  `Operations → Version History...` przez
  `ApplicationLogicHandler.open_remote_versions()` i
  `DialogHandler.set_remote_versions()` dla aktywnego lub zaznaczonego pliku
  zdalnego z sesją deklarującą `remote.versions` (katalogi są odrzucane).
  Pokazuje tabelę wersji (`Modified`, `Size`, `Author`, `Keep Forever`),
  pozwala pobrać zaznaczoną wersję do wybranego pliku lokalnego (przez plik
  tymczasowy `.qfpart`) oraz przywrócić ją po potwierdzeniu, po czym
  odświeża listę i panele. Wszystkie komunikaty błędów przechodzą przez
  `translation_manager.translate`.
* Trwałe wznawianie uploadów hosta — `RemoteUploadStateStore`
  (`app/remote/upload_state.py`) zapisuje w
  `~/.config/QuickFile/remote_uploads.json` rekordy przerwanych zadań
  (`task_id`, typ, źródła, cel i dozwolone opcje bez sekretów) oraz dla każdego
  pliku `source_path`, `remote_path`, rozmiar i `RemoteUploadSession`
  (`uri`, `offset`, `metadata` z filtrowaniem kluczy wrażliwych). Plik jest
  zapisywany atomowo z uprawnieniami `0600` i nigdy nie jest `settings.json`.
  `RemoteTransferManager` przekazuje `session` tylko providerom z
  `remote.resumable_upload`, zapisuje postęp/checkpoint i czyści wpis po
  udanym uploadzie oraz po zakończeniu zadania. `TaskQueueManager` odtwarza
  przerwane uploady jako wstrzymane zadania z zachowanym identyfikatorem i
  automatycznie wznawia je po otwarciu wymaganej sesji (także po restarcie
  aplikacji), a anulowanie usuwa zapisany stan.
* Import i nadpisywanie natywnych dokumentów — gdy włączono
  `convert_uploads`, nowy upload pliku `.docx`/`.xlsx`/`.pptx`/`.png` tworzy
  sesję resumable `POST /upload/drive/v3/files` z metadanymi docelowego typu
  MIME Google (`document`/`spreadsheet`/`presentation`/`drawing`), nazwą bez
  rozszerzenia i `X-Upload-Content-Type` źródłowego formatu. Wysyłanie na
  ścieżkę istniejącego natywnego dokumentu (np. `/Report.docx` dla Dokumentu
  `Report`) jest dozwolone, gdy skonfigurowany format eksportu należy do
  formatów importowalnych (`.docx`/`.xlsx`/`.pptx`/`.png`) i aktualizuje ten
  dokument przez `PATCH /upload/drive/v3/files/{id}` z `mimeType` natywnego
  dokumentu; formaty eksportu tylko do odczytu (np. `.pdf`, `.csv`, `.svg`)
  kończą się błędem nadpisania. Wznowienie `offset > 0` do natywnego dokumentu
  jest odrzucane; natywne typy bez eksportu (np. formularze) nadal nie mogą
  być nadpisywane. Gdy opcja `convert_uploads` jest wyłączona, upload
  `.docx`/`.xlsx`/`.pptx`/`.png` pozostaje zwykłym plikiem binarnym.
* Udostępnianie — `list_permissions()` (paginacja `GET
  /drive/v3/files/{id}/permissions`, `supportsAllDrives=true`, `fields` z
  `id, type, role, emailAddress, domain, displayName, deleted, pendingOwner,
  allowFileDiscovery, expirationTime, permissionDetails(permissionType,
  inheritedFrom, role, inherited)`), `create_permission()` (`POST`,
  `sendNotificationEmail` dla `user`/`group`, `transferOwnership=true` dla roli
  `owner`, bez ponawiania, opcjonalne `expirationTime`), `update_permission()`
  (`PATCH` roli i wygaśnięcia z `removeExpiration=true` przy czyszczeniu; rola
  `owner` ustawia `transferOwnership=true`) i `delete_permission()` (`DELETE`)
  zwracają/operują na `RemotePermission` z polami `expiration_time`,
  `inherited` i `inherited_from` odczytanymi z `permissionDetails`. Walidacja
  typu (`user`/`group`/`domain`/`anyone`), roli
  (`reader`/`commenter`/`writer`/`owner`), adresu e-mail, domeny, identyfikatora
  uprawnienia i wygaśnięcia odbywa się przed żądaniem sieciowym. Wygaśnięcie
  musi być zgodne z RFC 3339, zawierać strefę czasową, wskazywać przyszłą datę
  odległą o maksymalnie 365 dni i może dotyczyć wyłącznie uprawnień `user` lub
  `group`; jednoczesne ustawianie i usuwanie wygaśnięcia jest odrzucane. Ścieżka
  jest rozwiązywana przez `_lookup_entry()`, skróty podążają do celu, a
  udostępnienie korzenia profilu jest odrzucane. `transfer_ownership()` wymaga
  adresu e-mail i powiadomienia, odrzuca obecnego właściciela oraz wysyła
  `PATCH` z `transferOwnership=true` dla istniejącego użytkownika albo `POST`
  z `transferOwnership=true` (i opcjonalnie `moveToNewOwnersRoot=true`) bez
  ponowień. `get_share_link()` rozwiązuje ścieżkę przez
  `_resolve_permission_target()` (skróty podążają do celu, korzeń jest
  odrzucany) i pobiera `GET /drive/v3/files/{id}?fields=id, webViewLink&supportsAllDrives=true`;
  pusty lub niebezpieczny link (schemat inny niż `http`/`https` albo brak
  hosta) kończy się `RemoteFileSystemError`.
* Zarządzanie Shared Drives — provider 1.16.0 deklaruje
  `Capability.REMOTE_SHARED_DRIVES` (`remote.shared_drives`) i implementuje
  `create_shared_drive()` (`POST /drive/v3/drives` z `requestId`,
  `fields=id, name` i bez ponowień), `rename_shared_drive()`
  (`PATCH /drive/v3/drives/{id}`) oraz `delete_shared_drive()` (`DELETE`).
  Nazwa i identyfikator są walidowane przed siecią. Metody
  `list_shared_drive_permissions()`/`create_shared_drive_permission()`/
  `update_shared_drive_permission()`/`delete_shared_drive_permission()`
  operują na adresie `/drive/v3/files/{drive_id}/permissions` i dopuszczają
  role `reader`/`commenter`/`writer`/`organizer`/`fileorganizer`
  (`fileorganizer` jest wysyłane jako `fileOrganizer`), a rolę `owner`
  odrzucają. Współdzielą walidację i obsługę wygaśnięcia z uprawnieniami
  plików.
* Okno `Share...` (`ui/remote_share_dialog.py`) jest otwierane z
  `Operations → Share...` dla zaznaczonego wpisu zdalnego przez
  `DialogHandler.set_remote_sharing()` i
  `ApplicationLogicHandler.share_selected_item()`. Pokazuje tabelę uprawnień
  z rolą, odbiorcą, wygaśnięciem i dostępem (bezpośredni albo dziedziczony z
  Drive), pozwala dodać odbiorcę (opcjonalnie z wygaśnięciem dla użytkownika
  lub grupy), zmienić rolę, zmienić lub usunąć wygaśnięcie przez
  `RemoteExpirationDialog`, przenieść własność do użytkownika po potwierdzeniu
  oraz usunąć uprawnienie po potwierdzeniu. Uprawnienia dziedziczone są tylko
  do odczytu. Pole `Sharing link:` i przycisk `Copy Link` pobierają link przez
  `get_share_link()`, wyświetlają go i kopiują do schowka systemowego; błąd
  providera lub brak wsparcia kończy się komunikatem w oknie błędu. W trybie
  członków Shared Drive (parametry `drive_id`/`drive_name`) okno używa metod
  `*_shared_drive_permission()`, ról `reader`/`commenter`/`writer`/
  `organizer`/`fileorganizer` i ukrywa akcje linku oraz transferu własności.
  Wszystkie teksty przechodzą przez `translation_manager.translate`.
* Okno `Manage Shared Drives...` (`ui/shared_drives_dialog.py`) jest dostępne
  w dialogu połączenia tylko dla profili Google Drive i otwiera
  `SharedDrivesDialog`. Dialog listuje Shared Drives przez
  `list_shared_drives()`, pozwala utworzyć nowy dysk (`New...`), zmienić nazwę
  (`Rename...`), usunąć po potwierdzeniu (`Delete`), otworzyć członków
  (`Members...`, które uruchamia `RemoteShareDialog` w trybie Shared Drive)
  i odświeżyć listę (`Refresh`). Dialog połączenia tworzy tymczasowy
  filesystem przez skonfigurowaną wtyczkę i zamyka go w `finally`, a przy
  braku capability wyświetla komunikat o braku obsługi Shared Drives.
* Okno `Trash...` (`ui/remote_trash_dialog.py`) jest otwierane z
  `Operations → Trash...` przez `DialogHandler.set_remote_trash()` i
  `ApplicationLogicHandler.open_remote_trash()`. Działa dla aktywnego lub
  zaznaczonego adresu zdalnego, wymaga otwartej sesji i capability
  `remote.trash` (albo legacy `supports_trash() is True`); pokazuje tabelę
  wpisów kosza (`Name`, `Type`,
  `Size`, `Modified`), przyciski `Restore`, `Delete Permanently` (z
  potwierdzeniem), `Empty Trash` (z potwierdzeniem i aktywny tylko przy
  niepustym koszu), `Refresh` i `Close`, a po zmianie odświeża listę oraz
  panele po zamknięciu okna. Błędy providera są wyświetlane w oknie
  ostrzeżenia.
  Usuwanie zaznaczonych elementów zdalnych w panelu (`Delete`) pyta o
  potwierdzenie przeniesienia do kosza i kolejkuje akcję `trash` tylko wtedy,
  gdy wszystkie zaznaczone ścieżki należą do tej samej sesji z koszem; w
  przeciwnym razie (np. FTP/SFTP) pozostaje dotychczasowe trwałe `delete`.
  Akcja `trash` w `RemoteOperationManager` waliduje istnienie każdego wpisu
  przed pierwszą mutacją, nie przechodzi drzew katalogów, raportuje postęp i
  obsługuje anulowanie/pauzę.
* Tokeny — przed żądaniem odświeża token, gdy brakuje go lub wygasł (z
  marginesem 60 s), a po odpowiedzi HTTP 401 wymusza odświeżenie i ponawia
  żądanie raz. Brak tokenu odświeżania lub błąd odświeżenia kończy się
  `RemoteAuthenticationError`.
* Ponawianie — odpowiedzi HTTP 429, 500, 502, 503 i 504 są ponawiane do
  czterech prób łącznie (czyli maksymalnie trzy ponowienia). Opóźnienie pochodzi
  z nagłówka `Retry-After` (liczba sekund lub data HTTP, ograniczone do 30 s),
  a w braku poprawnego nagłówka rośnie wykładniczo: 0,5 s, 1 s, 2 s (górny
  limit 30 s). `sleep` jest wstrzykiwalny w konstruktorze do testów. Ponawianie
  obejmuje też fragmenty resumable upload (`PUT` na adresie sesji), ale nie
  obejmuje `mkdir`/`create_file`/`create_symlink` (`POST`), żeby uniknąć
  duplikatów. Nieudane po wyczerpaniu prób żądanie kończy się błędem z ostatnim
  kodem HTTP.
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

* Skróty Google Drive są mapowane na dowiązania symboliczne QuickFile, ale
  nadal brakuje wsparcia dla uprawnień POSIX i właściciela/grupy
  (`set_permissions()` i `set_ownership()` pozostają nieobsługiwane); Drive
  udostępnia własny model uprawnień przez okno `Share...` i metody
  `*_permission(s)`, a nie chmod/chown.
  `create_symlink()` tworzy skrót Drive, a nie zwykły link POSIX; jego cel musi
  istnieć w aktywnym providerze (korzeń profilu lub Shared Drive), a skróty
  wskazujące poza ten korzeń są oznaczone jako uszkodzone.
* Natywne dokumenty Google są pobierane i kopiowane przez eksport do formatu
  wybranego w `*_export_format` (domyślnie `.docx`/`.xlsx`/`.pptx`/`.png`);
  upload może nadpisać istniejący natywny dokument tylko wtedy, gdy jego
  skonfigurowany format eksportu jest zarazem formatem importowalnym
  (`.docx`/`.xlsx`/`.pptx`/`.png`; import z `convert_uploads` tworzy nowe
  natywne dokumenty). Formaty eksportu `.pdf`, `.csv`, `.svg` itp. są tylko do
  pobierania, kopiowania i zmiany nazwy. Wznowienie uploadu od `offset > 0` do
  natywnego dokumentu nie jest obsługiwane, a formularze, skrypty i inne
  nieobsługiwane typy natywne nadal nie mają eksportu ani importu i kończą
  operację czytelnym błędem.
* Wybór dysku współdzielonego z listy pokazuje tylko dyski zwrócone przez
  `drives.list` dla uwierzytelnionego konta; nadal można ręcznie wpisać
  identyfikator `shared_drive_id` w profilu, a przy braku dostępu do listy
  użytkownik może wybrać `My Drive`.
* Wyszukiwanie po stronie Drive zawęża zapytanie tylko zgrubnie (np.
  `name contains`), a dokładny wzorzec `fnmatch`, wielkość liter,
  rozszerzenia, pliki ukryte i wykluczenia sprawdza host po zbudowaniu ścieżek;
  dla każdego wyniku provider może pobrać metadane folderów nadrzędnych, jeśli
  nie ma ich w cache sesji. Sumy `md5`/`sha1`/`sha256` pochodzą z metadanych
  Drive tylko dla plików binarnych; `crc32` oraz natywne Dokumenty, Arkusze,
  Prezentacje i Rysunki nadal wymagają strumienia (eksportu), a metadanych nie
  da się użyć do weryfikacji pliku, którego Drive nie sklasyfikował jako
  binarnego.
* Wirtualne widoki Drive są tylko do odczytu i adresowane specjalnymi
  ścieżkami `/Starred`, `/Recent` i `/Shared with me`; nie są wpisami na
  liście katalogu głównego. Zmiany Drive są wykrywane cyklicznie (domyślnie co
  15 s) i odświeżają panele po zmianach; przy błędzie połączenia host wraca do
  pobrania nowego tokenu bazowego, więc zmiany z okresu błędu nie są
  raportowane.
* Plik docelowy powstaje dopiero po finalizacji, a przerwany upload jest
  wznawiany z zapisanej sesji Drive (`remote_uploads.json`) albo — gdy sesja
  wygasła lub brakuje stanu — od potwierdzonego rozmiaru istniejącego
  `.qfpart` w Drive. Historia wersji obejmuje pliki binarne; wersje natywnych
  dokumentów Google i skrótów nie są przeglądane ani przywracane.
* Google Drive pozwala na duplikaty nazw w jednym katalogu; QuickFile wykrywa
  kolizje przed operacjami, a przy odczycie, liście i mutacjach wybiera
  deterministyczny wpis kanoniczny. Pozostałe duplikaty nie są widoczne w
  panelu, dopóki kanoniczny wpis o tej nazwie nie zostanie usunięty lub
  przemianowany; ścieżka QuickFile nie pozwala zaadresować ukrytego duplikatu
  bezpośrednio. Skrót Drive wskazujący ukryty duplikat jest rozwiązywany do
  ścieżki kanonicznego wpisu (albo oznaczonego jako uszkodzony, jeśli nie da się
  zbudować ścieżki).

## Testy

* `tests/unit/test_remote_oauth.py` — PKCE, budowa URL, wymiana kodu,
  odświeżanie i odwoływanie tokenu (formularz, komunikaty błędów HTTP/sieci,
  brak tokenu), walidacja `state`, anulowanie, timeout, limit odpowiedzi i
  otwarcie przeglądarki (HTTP mockowane).
* `tests/unit/test_google_drive_plugin.py` — kontrakt wtyczki, konfiguracja
  klienta, brak zapisu sekretu, autoryzacja i mapowanie błędów, listowanie z
  paginacją, rozwiązywanie i cache folderów, pobieranie z offsetem/Range,
  odświeżanie tokenu po 401, `download_file()` bez sieci, sesje resumable
  (fragmenty 256 KiB, `308`, pusty plik), aktualizacja istniejącego pliku,
  wznawianie od offsetu, `copy_file()`, wszystkie mutacje
  (`mkdir`/`create_file`/`rename`/`remove`/`set_modified_time`), odrzucanie
  katalogów i natywnych dokumentów, eksport Dokumentów/Arkuszy/Prezentacji/
  Rysunków z rozszerzeniami i offsetem, zmianę nazwy natywnego dokumentu,
  kopiowanie eksportu, 403 braku zakresu, Shared Drives (`corpora`/`driveId`,
  korzeń dysku w zapytaniach i mutacjach), listowanie dysków współdzielonych
  przez `drives.list` (paginacja, deduplikacja, sortowanie, walidacja
  odpowiedzi i 403), rozwiązywanie skrótów do plików i katalogów (w tym
  uszkodzonych i natywnych dokumentów), wejście w katalog przez skrót,
  tworzenie skrótu przez `create_symlink()` z walidacją celu, zamykanie
  tymczasowego providera przez wtyczkę, ponawianie 429/5xx z
  `Retry-After`, backoffem, limitem prób i wyłączeniem ponowień dla `POST`
  tworzących, Drive permissions API (`list`/`create`/`update`/`delete`,
  paginacja, mapowanie pól, walidacja wejścia, skróty, błąd 503 bez ponowień
  dla `POST`), import wysyłanych plików `.docx`/`.xlsx`/`.pptx`/`.png` do
  natywnych dokumentów Google (opcja `convert_uploads`), nadpisywanie
  istniejącego natywnego dokumentu przez import i odrzucanie wznowienia
  `offset > 0` do natywnego dokumentu oraz deterministyczne rozwiązywanie
  duplikatów nazw: wybór najnowszego wpisu z remisem po identyfikatorze,
  preferencja zwykłego pliku nad natywnym dokumentem o tej samej nazwie
  wyświetlanej, zwijanie duplikatów w `listdir()`, paginacja zapytań wyszukania,
  spójny wybór folderu/skrótu folderowego i sekwencyjne usuwanie kanonicznych
  kopii, a także `get_share_link()` (ścieżka zwykła i przez skrót, walidacja
  pustych i niebezpiecznych linków, odrzucenie korzenia bez sieci) oraz
  konfigurowalne formaty eksportu natywnych dokumentów (rozszerzenia w
  `listdir()`, eksport przez `files.export`, rozwiązywanie wspólnego
  rozszerzenia kilku typów natywnych po kanonicznym wpisie, zmiana nazwy,
  odrzucenie nadpisywania formatem tylko do odczytu i powrót do domyślnych
  wartości przy nieprawidłowej opcji), a także kosz: paginowane listowanie
  `trashed = true` z ukrywaniem wpisów niejawnie usuniętych, sortowaniem i
  polami skrótów/natywnych dokumentów, `trash()`/`restore_from_trash()`/
  `delete_from_trash()` z czyszczeniem cache i walidacją identyfikatorów oraz
  `empty_trash()` dla My Drive i Shared Drive (`driveId`) z czyszczeniem cache,
  a także capabilities providera, wyszukiwanie Drive (`files.list` z
  paginacją, literalnym zawężeniem zapytania, rozszerzeniami natywnych
  dokumentów, skrótami plikowymi/katalogowymi i filtrami) oraz sumy kontrolne z
  metadanych bez pobierania bajtów (żądane algorytmy, `crc32`, natywne
  dokumenty i korzeń), a także `about.get` (pełne dane konta i limitu,
  nieograniczony limit, brakujące/nieprawidłowe pola i nieprawidłowa
  odpowiedź) oraz odwoływanie autoryzacji (refresh/access token, czyszczenie
  danych w pamięci, brak tokenu i błędy sieci), wirtualne widoki Drive
  (`/Starred`, `/Recent`, `/Shared with me`, podkatalogi, pobieranie i
  odrzucanie mutacji), Drive Changes API (token startowy, paginacja,
  mapowanie ścieżek, walidacja parametrów i odpowiedzi, profil Shared Drive)
  oraz rozszerzone uprawnienia i Shared Drives: wygaśnięcie (walidacja przed
  siecią, ustawianie i usuwanie), dziedziczenie z `permissionDetails`,
  transfer własności (promocja istniejącego członka albo nowy `POST`,
  `moveToNewOwnersRoot`, odrzucenie obecnego właściciela), tworzenie, zmiana
  nazwy i usuwanie Shared Drives (walidacja i brak ponowień `POST`) oraz
  członkowie Shared Drives z rolami `organizer`/`fileorganizer`.
* `tests/unit/test_remote_upload_state.py` — ścieżka i atomowy zapis stanu
  `remote_uploads.json` (`0600`, filtrowanie sekretów, odporność na uszkodzony
  plik), zapis/przywracanie sesji przez `RemoteTransferManager`, brak sesji
  dla providerów bez capability, typy `RemoteUploadSession`/`RemoteRevision`
  i domyślne odrzucanie historii wersji.
* `tests/unit/test_remote_changes.py` — token bazowy bez odświeżania przy
  pierwszym odpytaniu, emisja zmienionych ścieżek i przesuwanie tokenu, brak
  emisji dla pustej listy, reset tokenu po błędzie i ponowny baseline, polling
  tylko providerów z `remote.changes`, reakcja na otwarcie sesji, walidacja
  interwału, domyślne odrzucanie kontraktu oraz odświeżanie przez
  `FolderBrowser` tylko pasujących paneli zdalnych (w tym widoków wirtualnych
  i ścieżki `/`) i zatrzymywanie monitora.
* `tests/unit/test_remote_versions_dialog.py` — lista wersji, pobieranie do
  pliku przez `.qfpart`, potwierdzenie przywracania, odświeżanie i raportowanie
  błędów providera.
* `tests/unit/test_remote_trash_dialog.py` — tabela wpisów kosza, przyciski
  akcji, przywracanie, trwałe usuwanie i opróżnianie kosza z potwierdzeniem,
  odświeżanie i raportowanie błędów providera.
* `tests/unit/test_remote_operations.py` — akcja `trash` (walidacja wsparcia,
  korzenia i istnienia wpisów przed mutacją, brak rekurencji, postęp i
  anulowanie), model capabilities z zgodnością `supports_trash()`, wyszukiwanie
  providera z ponowną filtracją i fallbackiem do skanowania drzewa oraz sumy
  kontrolne z metadanych z fallbackiem i doliczaniem brakujących algorytmów
  strumieniem.
* `tests/unit/test_remote_share_dialog.py` — walidacja odbiorcy i typu,
  normalizacja żądania, etykiety (w tym wygaśnięcie i dostęp), tabela
  uprawnień, dodawanie/zmiana roli/usuwanie/odświeżanie, kopiowanie linku do
  schowka, raportowanie błędów, `RemoteExpirationDialog`, ustawianie i
  czyszczenie wygaśnięcia, transfer własności oraz tryb członków Shared Drive
  z rolami `organizer`/`fileorganizer`.
* `tests/unit/test_shared_drives_dialog.py` — listowanie Shared Drives,
  tworzenie z walidacją nazwy, zmiana nazwy, usuwanie z potwierdzeniem,
  otwieranie okna członków i raportowanie błędów odczytu/zapisu.
* `tests/unit/test_remote_oauth_dialog.py` — dialog postępu autoryzacji,
  anulowanie, raportowanie błędów i odblokowanie magazynu.
* `tests/unit/test_remote_connection_dialog.py` — ukrywanie pól OAuth, przycisk
  `Plugin settings...`, zapis publicznych opcji i sekretów w magazynie,
  wczytywanie i wybór Shared Drive (zapisany credential, autoryzacja w
  przeglądarce, blokada magazynu, anulowanie, błędy i `My Drive`) oraz
  przycisk `Account Info...` (widoczność, zapisany credential, autoryzacja,
  formatowanie konta/limitu/zużycia, brak limitu, anulowanie i błędy) oraz
  przycisk `Manage Shared Drives...` (widoczność, użycie zapisanego
  credentialu, jednorazowa autoryzacja, zamykanie providera, anulowanie,
  błędy i brak capability).
* `tests/unit/test_remote_session.py`, `tests/unit/test_remote_vault.py` —
  nasłuch otwarcia sesji dla wznawiania uploadów, konfiguracja wtyczki
  (`configured_plugin()`), cykl życia sekretów wtyczek,
  czasowe providery dla informacji o koncie i odwoływania autoryzacji,
  usuwanie wpisu z odwołaniem tokenu (także przy błędzie odwołania),
  odwoływanie przy niszczeniu odblokowanego magazynu i zgodność starych
  sejfów.
* `tests/unit/test_dialog_handler.py`, `tests/unit/test_remote_view.py` —
  użycie zapisanego credentialu, credentialu zwróconego z dialogu,
  autoryzacja w przeglądarce, anulowanie, otwieranie okna udostępniania
  `Share...` (`set_remote_sharing()`), kosza (`set_remote_trash()`) i historii
  wersji (`set_remote_versions()`) oraz routing usuwania do akcji
  `trash`/`delete`.
* `tests/unit/test_plugin_settings.py`,
  `tests/unit/test_plugin_settings_dialog.py`,
  `tests/unit/test_create_archive_dialog_settings.py` — walidacja
  `secret: true`, maskowanie pól i brak sekretów w `settings.json`.
* `tests/unit/test_remote_paths.py`, `tests/unit/test_remote_profiles.py`,
  `tests/unit/test_translations.py` — schemat `gdrive`, profile OAuth z polem
  `shared_drive_id` (walidacja, zgodność starych profili) i kompletność
  tłumaczeń; `tests/unit/test_remote_connection_dialog.py` dodatkowo sprawdza
  widoczność i zapis pola Shared Drive ID.

`docs/architecture/plugins/plugins.md` opisuje ogólny kontrakt
`RemoteFileSystemPlugin` i pole `secret` w `settings.schema`.
