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

## Testy

`tests/unit/test_notification_manager.py` sprawdza wybór kanału, mapowanie
ikon, fallback przy braku zasobnika, działanie bez okna głównego, tworzenie
ikony tylko raz oraz to, że błędy blokujące nadal używają okna modalnego.
`tests/unit/test_settings_dialog_layout.py` sprawdza zapis i odczyt opcji
w oknie ustawień.
