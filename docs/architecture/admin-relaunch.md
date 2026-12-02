# Ponowne uruchomienie z uprawnieniami administratora

Akcja **Plik → Uruchom ponownie jako administrator** zamyka bieżące okno
i startuje drugą instancję QuickFile z podwyższonymi uprawnieniami.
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
paneli) jest zapisywany **przed** uruchomieniem nowego procesu, aby zamykane
okno nie nadpisało ustawień już po starcie drugiej instancji. Na Linuksie
`pkexec` uruchamia aplikację z `HOME` użytkownika root, więc instancja
administratora korzysta z własnej konfiguracji w `/root/.config`; zapisany
stan wróci przy następnym zwykłym uruchomieniu. Na Windows podniesienie
uprawnień przez UAC zachowuje profil użytkownika, więc ustawienia są wspólne.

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
* `QT_QPA_PLATFORM` (jeśli ustawione).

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

## Zamknięcie bieżącej instancji

Dopiero po pomyślnym utworzeniu procesu wywoływane jest
`MainWindow.close()`. Standardowy `closeEvent` ponownie zapisuje stan,
zatrzymuje pulę wątków i wtyczki. Jeśli uruchomienie się nie powiedzie
(np. brak `pkexec`, odrzucone UAC), bieżące okno pozostaje otwarte.

## Komunikaty błędów

`AdminRelaunchError` niesie `reason` (`pkexec-not-found`,
`unsupported-platform`, `launch-failed`) oraz techniczny `detail`.
`ApplicationLogicHandler` tłumaczy te przypadki na komunikaty użytkownika;
sam moduł systemowy nie zna języka interfejsu.

## Testy

* `tests/unit/test_admin_relaunch.py` — budowa polecenia dla Linuksa
  (z zachowaniem zmiennych sesji i bez shella), Windows i macOS, wykrywanie
  uprawnień, brak `pkexec`, nieobsługiwana platforma i błąd uruchomienia.
* `tests/unit/test_application_logic_handler.py` — potwierdzenie akcji,
  zapis stanu przed startem, zamknięcie okna, blokada przy aktywnych zadaniach,
  informacja o już podniesionych uprawnieniach i tłumaczone błędy.
* `tests/unit/test_icon_manager.py` — ikona akcji w menu.
