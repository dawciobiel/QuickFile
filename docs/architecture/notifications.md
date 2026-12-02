# Powiadomienia

QuickFile ma dwa kanały powiadomień o zakończeniu zadań w tle i o błędach
nieblokujących:

1. **Dymki w aplikacji** (`ui.notification_popup.NotificationPopup`) — domyślne
   zachowanie. Pojawiają się nad prawym dolnym rogiem okna głównego,
   niezależnie od systemu i dostępności zasobnika systemowego.
2. **Powiadomienia systemowe** — opcjonalne, włączane w
   **Ustawienia → Notifications → Use system notifications**
   (`system_notifications_enabled`, domyślnie `False`).

## Działanie

`app.notification_manager.NotificationManager.show_notification` najpierw
sprawdza, czy użytkownik włączył powiadomienia systemowe i czy system
udostępnia zasobnik (`QSystemTrayIcon.isSystemTrayAvailable()`). Jeśli tak,
wyświetla powiadomienie przez `QSystemTrayIcon.showMessage` z tytułem równym
`QApplication.applicationName()` (fallback `QuickFile`) i czasem 5000 ms.

Mapowanie poziomu powiadomienia na ikonę systemową:

* sukces i informacja → `Information`,
* błąd nieblokujący → `Critical`.

Jeżeli opcja jest wyłączona, system nie ma zasobnika albo nie da się utworzyć
`QSystemTrayIcon`, menedżer wraca do dymka w aplikacji. Dzięki temu włączenie
opcji nigdy nie ukrywa powiadomienia.

Ikona zasobnika jest tworzona leniwie, tylko raz, i używana ponownie przy
kolejnych powiadomieniach. Powiadomienia systemowe działają także wtedy, gdy
okno główne nie jest dostępne (`parent_window is None`); w tym przypadku dymek
w aplikacji nie może zostać pokazany.

Błędy blokujące (`show_blocking_error`) nadal otwierają modalny
`QMessageBox.critical` i nie wysyłają powiadomienia systemowego — użytkownik
musi potwierdzić błąd.

## Kiedy powstają powiadomienia

`MainWindow.on_task_finished` jest podłączony do
`TaskQueueManager.task_finished`, więc powiadomienie powstaje po każdym
zakończonym zadaniu, także anulowanym lub błędnym:

* `FINISHED` → `show_success` („Task '{task}' completed.”),
* `CANCELLED` → `show_info` („Task '{task}' cancelled.”),
* `ERROR` → `show_error` z treścią `task.details`, bez blokującego okna.

Każdy typ zadania ma własną opcję `notify_on_<type>` w
**Ustawienia → Notifications** (np. `notify_on_copy`). Gdy opcja jest
wyłączona, żadne powiadomienie dla tego typu nie jest tworzone — ani dymek,
ani powiadomienie systemowe. Opcje domyślnie są włączone.

Błąd zadania jest teraz powiadomieniem nieblokującym; szczegóły pozostają
widoczne w panelu kolejki zadań. `show_blocking_error` nadal obsługuje błędy
walidacji i inne sytuacje wymagające potwierdzenia.

## Test powiadomień w Ustawieniach

Strona **Notifications** pokazuje, czy system udostępnia zasobnik
(`QSystemTrayIcon.isSystemTrayAvailable()`), oraz ma przycisk
**Send test notification**. Przycisk wysyła `show_info` z parametrem
`use_system` równym aktualnemu stanowi checkboxa **Use system notifications**,
więc kanał można sprawdzić przed zapisaniem ustawień. Gdy zasobnik jest
niedostępny, wybierany jest dymek w aplikacji.

`NotificationManager.show_success/show_error/show_info` przyjmują opcjonalny
`use_system`; `None` oznacza użycie zapisanej opcji. Dzięki temu podgląd
w Ustawieniach nie musi tymczasowo zmieniać `settings.json`.

## Testy

`tests/unit/test_notification_manager.py` sprawdza wybór kanału, mapowanie
ikon, fallback przy braku zasobnika, działanie bez okna głównego, tworzenie
ikony tylko raz oraz to, że błędy blokujące nadal używają okna modalnego.
`tests/unit/test_task_notifications.py` sprawdza powiadomienia po zakończeniu
zadania dla statusów sukcesu, błędu i anulowania oraz respektowanie opcji
`notify_on_<type>`.
`tests/unit/test_settings_dialog_layout.py` sprawdza przycisk powiadomienia
testowego, wybór kanału na podstawie checkboxa, komunikat o dostępności
zasobnika oraz zapis i odczyt opcji w oknie ustawień.
