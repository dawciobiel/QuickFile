# Ponowne uruchomienie z uprawnieniami administratora

Akcja **Plik → Uruchom ponownie jako administrator** ukrywa bieżące okno
i startuje drugą instancję QuickFile z podwyższonymi uprawnieniami. Po
zamknięciu instancji administratora zwykłe okno wraca z tym samym stanem.
Implementacja: `app/admin_relaunch.py` (logika systemowa) oraz
`ApplicationLogicHandler.relaunch_as_admin` (dialog i cykl życia okna).

## Warunki wstępne

Przed uruchomieniem akcja sprawdza dwa przypadki:

1. **Aplikacja już działa jako root / administrator** — wyświetla informację
   i nic nie robi.
2. **W kolejce są aktywne zadania** — wyświetla informację
   „Poczekaj na zakończenie uruchomionych zadań…”. Druga instancja
   operowałaby na tych samych plikach, więc najpierw trzeba zakończyć pracę.

Po potwierdzeniu przez użytkownika stan sesji (geometria okna i ścieżki
paneli) jest zapisywany **przed** uruchomieniem nowego procesu, aby ukrywane
okno nie nadpisało ustawień już po starcie drugiej instancji. Na Linuksie
`pkexec` uruchamia aplikację z `HOME` użytkownika root, więc instancja
administratora korzysta z własnej konfiguracji w `/root/.config`; zwykła
instancja zachowuje swój stan i wraca po zamknięciu roota. Na Windows
podniesienie uprawnień przez UAC zachowuje profil użytkownika, więc ustawienia
są wspólne.

## Linux

Używany jest `pkexec`, który uruchamia program przez agenta polkit i pokazuje
systemowe okno autoryzacji. `pkexec` czyści środowisko, dlatego polecenie
przechodzi przez `env` i przekazuje zmienne potrzebne do połączenia z sesją
graficzną:

* `DISPLAY`,
* `WAYLAND_DISPLAY`,
* `XAUTHORITY`,
* `DBUS_SESSION_BUS_ADDRESS`,
* `XDG_RUNTIME_DIR`,
* `QT_QPA_PLATFORM` (jeśli ustawione),
* `TMPDIR` (żeby obie instancje widziały ten sam katalog pliku potwierdzenia).

Puste lub nieobecne zmienne są pomijane. Gdy `pkexec` nie jest zainstalowany,
użytkownik dostaje komunikat z propozycją instalacji polkit lub ręcznego
uruchomienia aplikacji z uprawnieniami administratora.

## Windows

Wywoływane jest `ShellExecuteW` z czasownikiem `runas`, co pokazuje okno UAC.
Argumenty są składane przez `subprocess.list2cmdline`. Wynik mniejszy lub
równy 32 oznacza błąd lub anulowanie okna UAC i kończy się komunikatem,
bez zamykania bieżącego okna.

## macOS

Uruchamiany jest `osascript` z poleceniem
`do shell script … with administrator privileges`. Ścieżka i argumenty są
cytowane przez `shlex.join` oraz escapowane dla AppleScript.

## Weryfikacja startu (handshake)

Samo utworzenie procesu nie wystarcza: `pkexec` może zostać anulowany albo
nowa instancja może się wywalić, zanim Qt w ogóle wystartuje. Dlatego:

1. Bieżąca instancja tworzy unikalną ścieżkę
   `/tmp/quickfile-relaunch-<pid>-<czas>.ack` i przekazuje ją jako
   `--relaunch-ack=...`.
2. Nowa instancja usuwa ten argument z `sys.argv`, a po `window.show()` i
   aktywowaniu okna zapisuje do pliku swój PID (`O_CREAT | O_EXCL`). Plik
   powstaje jako root, ale ma tryb `0644`, żeby czytająca go zwykła instancja
   miała dostęp. Ścieżka jest walidowana, żeby podniesiona instancja nie
   mogła nadpisać dowolnego pliku. Po 60 s właściciel usuwa potwierdzenie;
   dzięki temu w `/tmp` nie zostają stare pliki, nawet jeśli zwykła instancja
   nie mogła ich skasować (sticky bit nie pozwala jej usuwać plików roota).
3. Bieżąca instancja co 250 ms sprawdza plik potwierdzenia i stan procesu
   (maksymalnie 120 s). Po odczytaniu poprawnego PID **ukrywa** swoje okno
   i nadal obserwuje launcher. Limit 120 s dotyczy tylko fazy startu; po
   potwierdzeniu nie obowiązuje.
4. Gdy proces zakończy się przed potwierdzeniem, okno zostaje otwarte,
   a użytkownik dostaje komunikat z kodem wyjścia i końcówką logu
   `logs/relaunch.log`. Kod 126/127 oznacza anulowaną lub odrzuconą
   autoryzację. Kod `0` bez potwierdzenia oznacza, że podniesiona instancja
   po prostu została zamknięta — nie jest to błąd i nie pokazuje dialogu.
5. Po przekroczeniu limitu czasu launcher jest kończony (`terminate()`),
   żeby nie powstała druga instancja po zamknięciu okna dialogowego.

`launch_with_privileges` przekierowuje stdout i stderr launchera do
`logs/relaunch.log`, więc błędy `pkexec`, brakujące biblioteki i problemy
z pluginem platformy Qt są widoczne w komunikacie błędu zamiast ginąć
w terminalu.

## Ukrycie i powrót do zwykłej instancji

Po odebraniu potwierdzenia bieżące okno nie jest zamykane, tylko ukrywane.
Proces pozostaje rodzicem `pkexec`, więc gdy użytkownik zamknie okno roota,
launcher kończy się, a oryginalna instancja pokazuje swoje okno ponownie
(`show()`, `raise_()`, `activateWindow()`) i odświeża widoki. Użytkownik
wraca do tych samych paneli i stanu sesji, zamiast zostać bez uruchomionej
aplikacji.

Aby ukrycie ostatniego okna nie zakończyło pętli zdarzeń, na czas ukrycia
ustawiane jest `WA_QuitOnClose = False`, a po powrocie `True`. Gdy podniesiona
instancja zakończy się błędem, oryginalne okno wraca **przed** pokazaniem
komunikatu o błędzie. Jeśli uruchomienie się nie powiedzie przed
potwierdzeniem (brak `pkexec`, odrzucone UAC, anulowana autoryzacja, crash),
bieżące okno pozostaje widoczne.

Na Windows `ShellExecuteW` nie zwraca uchwytu procesu, więc nie da się wykryć
zamknięcia podniesionej instancji. Tam po potwierdzeniu bieżące okno jest
zamykane, a użytkownik uruchamia QuickFile ponownie sam.

## Komunikaty błędów

`AdminRelaunchError` niesie `reason` (`pkexec-not-found`,
`unsupported-platform`, `launch-failed`) oraz techniczny `detail`.
`ApplicationLogicHandler` tłumaczy te przypadki na komunikaty użytkownika;
sam moduł systemowy nie zna języka interfejsu.

## Testy

* `tests/unit/test_admin_relaunch.py` — budowa polecenia dla Linuksa
  (z zachowaniem zmiennych sesji i bez shella), Windows i macOS, wykrywanie
  uprawnień, brak `pkexec`, nieobsługiwana platforma, błąd uruchomienia,
  przekierowanie logu oraz plik potwierdzenia (walidacja ścieżki, zapis PID,
  brak nadpisania).
* `tests/unit/test_application_logic_handler.py` — potwierdzenie akcji,
  zapis stanu przed startem, ukrycie okna po potwierdzeniu, powrót po
  zamknięciu instancji roota, anulowana autoryzacja, crash z logiem, timeout
  tylko przed potwierdzeniem, blokada przy aktywnych zadaniach, informacja
  o już podniesionych uprawnieniach i tłumaczone błędy.
* `tests/unit/test_icon_manager.py` — ikona akcji w menu.
