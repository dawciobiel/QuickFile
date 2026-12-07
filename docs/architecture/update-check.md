# Sprawdzanie aktualizacji aplikacji

Akcja **Pomoc → Sprawdź aktualizacje** (`help.check_updates`) porównuje
uruchomioną wersję QuickFile z najnowszym oficjalnym wydaniem na GitHubie.
Gdy dostępna jest nowsza wersja, użytkownik może pobrać paczkę wydania
bezpośrednio z okna komunikatu. Kopia zarządzana przez pip pobiera wheel
`QuickFile-<wersja>-py3-none-any.whl`; build PyInstaller pobiera archiwum
swojej platformy (`QuickFile-<wersja>-<system>-<machine>.tar.gz` albo `.zip`).
Pobranie jest weryfikowane sumą SHA-256 z manifestu `SHA256SUMS`. W kopii
zarządzanej przez pip aplikacja może następnie zainstalować wheel; build
PyInstaller dostaje instrukcję ręcznej podmiany, a kopie źródłowe i Nix —
instrukcję ręcznej instalacji wheelu.

Implementacja: `app/update_checker.py` (pobranie i porównanie wersji),
`app/release_assets.py` (nazwy archiwów platform), `utils/update_check_dialog.py`
(wynik w oknie komunikatu) oraz `ApplicationLogicHandler.check_for_updates`.

## Przebieg

1. Wybranie akcji w menu uruchamia zadanie w `QThreadPool`, więc okno nie
   zamarza, a użytkownik może dalej korzystać z aplikacji.
2. Wysyłane jest żądanie `GET` do
   `https://api.github.com/repos/dawciobiel/QuickFile/releases/latest`
   z nagłówkami `Accept: application/vnd.github+json` oraz
   `User-Agent: QuickFile/<wersja>`. GitHub wymaga nagłówka `User-Agent`.
3. Odpowiedź jest ograniczona do 1 MiB i musi być obiektem JSON z niepustym
   polem `tag_name`. Tag może mieć przedrostek `v`, np. `v0.21.74`. Wersje są
   porównywane liczbowo, segment po segmencie, z dopełnieniem zerami, więc
   `0.21.100` jest nowsze niż `0.21.99`.
4. Gdy tag jest nowszy niż `__version__`, okno pokazuje tytuł
   „Aktualizacja dostępna” i adres `html_url` wydania. W przeciwnym razie
   pojawia się informacja, że używana jest najnowsza wersja.
5. Błąd sieci, niepoprawny JSON, brak `tag_name` lub tag niebędący wersją
   kończą się komunikatem ostrzegawczym. Wyjątek nie wydostaje się z zadania
   w tle i nie zamyka aplikacji.

## Kanał aktualizacji

Ustawienie `update_channel` wybiera kanał w **Ustawienia → Updates**:

* `stable` (domyślny) — odpytywany jest
  `https://api.github.com/repos/dawciobiel/QuickFile/releases/latest`, który
  zwraca najnowsze wydanie niebędące wersją wstępną ani szkicem.
* `beta` — odpytywana jest lista
  `https://api.github.com/repos/dawciobiel/QuickFile/releases?per_page=30`.
  Aplikacja pomija szkice i tagi niebędące poprawną wersją, a następnie wybiera
  najwyższą wersję spośród wszystkich wydań, łącznie z wersjami wstępnymi.
  Kanał beta widzi więc także wydania stabilne; po przełączeniu z powrotem na
  stabilny użytkownik otrzyma nowsze wydanie finalne, jeśli istnieje.

Tag jest normalizowany do formatu PEP 440 przez `packaging.version.Version`:
`v0.22.0-beta.1` i `v0.22.0b1` dają `0.22.0b1`. Ta sama postać trafia do nazwy
wheelu i manifestu, więc pobieranie i instalacja działają bez zmian. Porównanie
wersji jest liczbowe: `0.22.0b2 > 0.22.0b1` oraz `0.22.0 > 0.22.0b1`.

Wydanie z tagiem wersji wstępnej musi być opublikowane jako **prerelease**
(`gh release create --prerelease`). Skrypt publikujący rozpoznaje to po tagu,
dzięki czemu `/releases/latest` nigdy nie zaproponuje bety użytkownikom kanału
stabilnego.

## Motywy

Aktualizacje motywów korzystają z tego samego tagu co sprawdzenie aplikacji:
`app.theme_updater` czyta `theme-index.json` z
`https://github.com/dawciobiel/QuickFile/releases/download/<tag>/theme-index.json`.
Kanał stabilny wskazuje więc najnowsze wydanie finalne, a beta może wskazać
prerelease. Pobranie jest weryfikowane rozmiarem i SHA-256 z indeksu, a paczka
musi zawierać dokładnie ten motyw i wersję, które opisuje wpis. Szczegóły:
`docs/architecture/themes.md`.

## Tłumaczenia

Aktualizacje tłumaczeń korzystają z tego samego tagu co sprawdzenie aplikacji:
`app.translation_updater` czyta `translation-index.json` z
`https://github.com/dawciobiel/QuickFile/releases/download/<tag>/translation-index.json`.
Kanał stabilny wskazuje więc najnowsze wydanie finalne, a beta może wskazać
prerelease. Pobranie jest weryfikowane rozmiarem i SHA-256 z indeksu, a paczka
musi zawierać dokładnie ten język i wersję, które opisuje wpis. Instalacja trafia
do `~/.config/QuickFile/translations/<id>` i jest scalana z wbudowanym plikiem:
klucze z paczki wygrywają, brakujące pochodzą z aplikacji. Akcja **Ustawienia →
General → Check for Translation Updates** pokazuje listę i pyta przed instalacją;
nowe teksty zaczną obowiązywać po restarcie. Szczegóły:
`docs/architecture/translations.md`.

## Zasoby (ikony, obrazy i dźwięki)

Aktualizacje zasobów korzystają z tego samego tagu co sprawdzenie aplikacji:
`app.resource_updater` czyta `resource-index.json` z
`https://github.com/dawciobiel/QuickFile/releases/download/<tag>/resource-index.json`.
Kanał stabilny wskazuje więc najnowsze wydanie finalne, a beta może wskazać
prerelease. Pobranie jest weryfikowane rozmiarem i SHA-256 z indeksu, a paczka
musi zawierać dokładnie tę rodzinę zasobów i wersję, które opisuje wpis.
Instalacja trafia do `~/.config/QuickFile/resources/<id>` i jest nakładana
plik po pliku na wbudowane `resources/icons`, `resources/images` oraz
`resources/sounds`; motywy, tłumaczenia, pliki `.ui` i konfiguracja nie
podlegają tej aktualizacji. Akcja
**Ustawienia → Appearance → Icons, Images and Sounds → Check for Resource
Updates** pokazuje listę i pyta przed instalacją; nowe pliki obowiązują po
restarcie. Szczegóły: `docs/architecture/resources.md`.

## Konfiguracja i `.ui`

Konfiguracja użytkownika (`~/.config/QuickFile/settings.json`) nie jest
pobierana z feedu i nigdy nie jest zastępowana. `SettingsManager` wczytuje
najpierw wartości domyślne bieżącej wersji, a następnie nakłada zapisane
wybory użytkownika — nowe klucze pojawiają się więc automatycznie z
domyślnymi wartościami, a stare wybory przetrwają aktualizację.

Pliki `.ui` są związane z kodem Pythona, który je ładuje, i dlatego są
dostarczane razem z aplikacją (wheel oraz binarium PyInstaller), a nie przez
`app.resource_installer`. `ui` nie jest rodziną zasobów i nie podlega
nakładaniu z katalogu użytkownika. Pełna polityka:
`docs/architecture/configuration.md`.

## Pobieranie paczki

Przy nowszym wydaniu okno pyta „Czy pobrać teraz paczkę?”. Po wybraniu
miejsca zapisu pobieranie odbywa się w tle:

1. Z wydania pobierany jest manifest
   `https://github.com/dawciobiel/QuickFile/releases/download/<tag>/SHA256SUMS`.
   Manifest ma format `sha256sum`: 64 znaki małej litery hasha, odstęp
   (opcjonalnie `*`) i **sama nazwa pliku** bez ścieżki. Puste linie są
   pomijane; duplikat nazwy, niepoprawny hash albo ścieżka przerywają pracę.
2. Na podstawie rodzaju instalacji wybierana jest dokładnie jedna paczka:
   * **pip, źródła, Nix** — wheel `quickfile-<wersja>-*.whl` (porównanie bez
     względu na wielkość liter). Brak paczki albo kilka pasujących paczek to
     błąd — aplikacja nie zgaduje.
   * **PyInstaller** — archiwum platformy
     `QuickFile-<wersja>-<system>-<machine>.tar.gz` lub `.zip`. Nazwa jest
     wyliczana przez `app.release_assets.archive_name` z tych samych reguł co
     builder archiwów: `Darwin` → `macos`, `Windows` → `windows`,
     `AMD64`/`x64` → `x86_64`, `arm64` → `aarch64`. W manifeście musi być
     dokładnie ta nazwa (porównanie bez względu na wielkość liter); brak
     archiwum dla bieżącej platformy kończy się czytelnym błędem.
3. Plik jest zapisywany do pliku tymczasowego w katalogu docelowym. SHA-256
   jest liczony w trakcie transmisji razem z rozmiarem (limit 512 MiB).
4. Po zgodności hasha plik tymczasowy jest atomowo przenoszony na wybraną
   nazwę. Przy niezgodności, przekroczeniu limitu albo błędzie sieci plik
   tymczasowy jest usuwany, więc nie zostaje częściowa „paczka”.

Po sukcesie okno pokazuje nazwę pliku, ścieżkę i informację, że suma SHA-256
jest zgodna z manifestem. Manifest i paczka pochodzą z tego samego wydania
GitHub; mechanizm wykrywa uszkodzenie transmisji i podmianę pliku, ale nie
zastępuje podpisów kryptograficznych.

Wydania publikują wheel i archiwa binarne oraz manifest przez
`scripts/publish_plugin_packages.py --extra-asset`. Manifest `SHA256SUMS`
obejmuje **wszystkie** assety wydania (paczki wtyczek, indeksy, wheel i
archiwa platform) i jest wysyłany jako ostatni.

## Instalowanie paczki

Po pobraniu i weryfikacji paczki okno sprawdza, jak zarządzana jest działająca
kopia QuickFile (`app.update_installer.installation_kind`):

* **pip** (`INSTALL_PIP`) — okno pyta „Czy zainstalować teraz aktualizację?”.
  Po potwierdzeniu w tle uruchamiane jest
  `python -m pip install --upgrade --no-deps --no-index <wheel>`. Po sukcesie
  okno pokazuje numer wersji i prosi o ponowne uruchomienie QuickFile; nowa
  wersja zaczyna działać dopiero po restarcie.
* **PyInstaller** (`INSTALL_FROZEN`) — pobierane jest archiwum platformy, a
  okno pokazuje miejsce zapisania i instrukcję: zamknąć QuickFile, rozpakować
  archiwum, zastąpić obecną instalację rozpakowanymi plikami i uruchomić
  aplikację ponownie. Aplikacja nie rozpakowuje ani nie podmienia plików
  automatycznie, więc nie może przerwać własnej podmiany.
* **źródła, Nix, nieznana instalacja** — pip nie jest uruchamiany. Okno
  pokazuje, gdzie zapisano wheel, i prosi o instalację ręczną.

`pip install` dostaje wyłącznie plik, którego SHA-256 został wcześniej
potwierdzony. Opcje `--no-index` i `--no-deps` nie pozwalają pobrać niczego
z sieci ani doinstalować zależności. Błąd pip jest pokazywany w oknie, a
aplikacja działa dalej. Instalacja nie restartuje aplikacji automatycznie.

Implementacja: `app/update_installer.py`; testy:
`tests/unit/test_update_installer.py`.

## Czego ta wersja nie robi

* Nie instaluje automatycznie aktualizacji w kopiach spoza pip. W buildzie
  PyInstaller pobiera archiwum platformy i pokazuje instrukcję ręcznej
  podmiany; w kopiach źródłowych i Nix pokazuje miejsce zapisania wheelu.
* Nie rozpakowuje archiwum, nie podmienia plików binarium i nie restartuje
  aplikacji po aktualizacji.
* Nie sprawdza niczego automatycznie przy starcie — jedynym wyzwalaczem jest
  jawne polecenie użytkownika.
* Nie publikuje wersji beta jako binariów bez kodu źródłowego — kanał beta
  korzysta z tych samych wheeli i archiwów co wersja stabilna.
* Nie podpisuje manifestu kluczem GPG.

Testy: `tests/unit/test_update_checker.py`,
`tests/unit/test_update_installer.py`,
`tests/unit/test_release_download.py` i
`tests/unit/test_publish_plugin_packages.py`. Wszystkie połączenia sieciowe
i wywołania pip są wstrzykiwane, więc testy nie łączą się z GitHubem ani nie
modyfikują środowiska.
