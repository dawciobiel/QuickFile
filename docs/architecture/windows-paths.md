# Windows: długie ścieżki i nazwy plików

Zwykłe wywołania Win32 kończą się na `MAX_PATH` (260 znaków). Windows pozwala
obejść ten limit dla ścieżek absolutnych, dodając prefiks rozszerzony:
`\\?\C:\...` dla dysków i `\\?\UNC\server\share\...` dla udziałów sieciowych.
QuickFile dodaje ten prefiks tylko na granicy systemu plików, więc nazwa pliku
i ścieżka widziana przez użytkownika pozostają bez zmian — nic nie jest
skracane ani przemianowywane.

Implementacja: `utils/win_paths.py`; testy: `tests/unit/test_win_paths.py`
(logika na każdej platformie) oraz `tests/unit/test_windows_long_paths.py`
(prawdziwe ścieżki > 260 znaków, tylko Windows).

## Konwersja ścieżek

`extended_path(path, system=None)`:

* na Linuksie i macOS zwraca ścieżkę bez zmian,
* dla `C:\katalog\plik` zwraca `\\?\C:\katalog\plik`,
* dla `\\serwer\udział\plik` zwraca `\\?\UNC\serwer\udział\plik`,
* normalizuje `/`, `.` i `..` przed dodaniem prefiksu, bo prefiks wyłącza
  normalizację Win32,
* zostawia bez zmian ścieżki względne, ścieżki względne dysku (`C:plik`) i
  ścieżki zaczynające się od pojedynczego `\`, bo nie da się ich bezpiecznie
  rozszerzyć,
* nie podwaja prefiksu, jeśli ścieżka już go ma; ścieżki urządzeń `\\.\`
  również zostają bez zmian.

`display_path(path)` usuwa prefiks przed pokazaniem ścieżki w komunikacie,
logu lub etykiecie. Dzięki temu użytkownik nigdy nie widzi `\\?\`.

## Walidacja nazw

Windows nie pozwala zapisać niektórych nazw nawet z prefiksem. Przed utworzeniem
pliku, folderu albo zmianą nazwy `FileManager` sprawdza:

* puste nazwy oraz `.` i `..`,
* znaki `<>:"/\|?*` i znaki sterujące,
* końcową spację lub kropkę,
* nazwy zarezerwowane: `CON`, `PRN`, `AUX`, `NUL`, `CONIN$`, `CONOUT$`,
  `COM1`–`COM9`, `LPT1`–`LPT9` oraz warianty z górnym indeksem — również z
  rozszerzeniem, np. `CON.txt`,
* długość większą niż 255 jednostek UTF-16 (NTFS nadal ogranicza pojedynczy
  składnik nazwy, niezależnie od długości całej ścieżki).

Każdy przypadek daje komunikat w języku interfejsu zamiast `OSError` z głębi
operacji. Walidacja działa tylko na Windows; Linuks i macOS zachowują swoje
zasady, np. nazwy z `:` lub `?`.

## Pokryte operacje

Prefiks jest używany w:

* `file_operations/file_manager.py` — tworzenie pliku/folderu, zmiana nazwy,
  pomocnicze kopiowanie,
* `copy_operation` — kopiowanie plików i drzew katalogów,
* `move_operation` — przenoszenie przez `os.rename` i fallback kopiuj+usuń,
* `delete_operation` — trwałe usuwanie i próba kosza; kosz najpierw dostaje
  zwykłą ścieżkę, a przy błędzie ponawia z rozszerzoną,
* `zip_archiver` — tworzenie archiwum i rozpakowywanie, w tym długie nazwy
  wpisów ZIP,
* `search_standard` — przeszukiwanie długich katalogów; wykluczenia są
  porównywane po znormalizowanej ścieżce, a wyniki trafiają do UI bez prefiksu,
* `checksum_standard` — obliczanie sum kontrolnych długich plików,
* `file_splitter` — dzielenie i scalanie plików, w tym plik `.crc32`,
* `standard_viewer` — odczyt tekstu i obrazów; obraz jest wczytywany z bajtów,
  więc Qt nie musi otwierać ścieżki rozszerzonej,
* `standard_editor` — wczytywanie, przeładowanie i zapis pliku, także przez
  **Save As**.

Wszystkie operacje nadal posługują się zwykłą ścieżką w interfejsie, nazwach
plików i rejestrach otwartych okien; prefiks istnieje wyłącznie w wywołaniach
systemu plików.

## Bezpieczeństwo

Prefiks nie omija uprawnień ani ACL. `extended_path` nie przyjmuje ścieżek
względnych, więc nie zmienia znaczenia ścieżki roboczej procesu. Rozpakowywanie
ZIP nadal sprawdza, czy każdy wpis mieści się w katalogu docelowym (ochrona
przed „zip slip”), a porównanie ścieżek jest niezależne od wielkości liter na
Windows.

## Weryfikacja

Logika prefiksów i nazw jest testowana na każdej platformie bez dotykania
dysku. Prawdziwe zachowanie Windows sprawdza osobny job `windows-paths` w
`.github/workflows/ci.yml`: tworzy katalogi o ścieżce > 260 znaków i uruchamia
na nich `FileManager`, kopiowanie, przenoszenie, trwałe usuwanie, ZIP,
wyszukiwanie, checksumy, dzielenie/scalanie oraz podgląd i edytor.
