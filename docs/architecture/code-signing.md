# Podpisywanie i notaryzacja binariów

Wydanie publikuje binaria Windows i macOS nawet bez certyfikatów. Podpisywanie
jest opcjonalne i włącza się samymi sekretami repozytorium: gdy ich brak,
`scripts/package_builder/sign_binary.py` wypisuje ostrzeżenie i kończy się
sukcesem, więc dotychczasowa ścieżka wydania się nie zmienia. Gdy sekrety są
niekompletne, skrypt kończy się błędem, żeby nie opublikować po cichu
niepodpisanego binarium.

Implementacja: `scripts/package_builder/sign_binary.py`; testy:
`tests/unit/test_sign_binary.py`; workflow:
`.github/workflows/plugin-release.yml`.

## Wybór platformy

`detect_signing(system, environ=..., which=...)` zwraca konfigurację albo
`None`:

* `linux` i `none` — podpisywanie nie jest wymagane, zawsze `None`.
* `windows` — konfiguracja Windows, gdy ustawiono którykolwiek sekret Windows.
* `macos` — konfiguracja macOS, gdy ustawiono którykolwiek sekret macOS.

Dla Windows i macOS „żaden sekret” oznacza brak podpisywania, a „część
sekretów” oznacza błąd `SigningError` z listą brakujących nazw. Dzięki temu
literówka w nazwie sekretu nie kończy się cichym wydaniem bez podpisu.

## Windows

Wymagane sekrety:

| Sekret | Znaczenie |
| --- | --- |
| `QUICKFILE_WINDOWS_CERTIFICATE_BASE64` | plik `.pfx` zakodowany w base64 |
| `QUICKFILE_WINDOWS_CERTIFICATE_PASSWORD` | hasło do pliku `.pfx` |

Opcjonalne:

| Zmienna | Znaczenie |
| --- | --- |
| `QUICKFILE_WINDOWS_TIMESTAMP_URL` | serwer znacznika czasu, domyślnie `http://timestamp.digicert.com` |
| `QUICKFILE_SIGNTOOL` | pełna ścieżka do `signtool.exe` |

Certyfikat jest dekodowany jako ścisły base64. `signtool` jest szukany w
kolejności: zmienna `QUICKFILE_SIGNTOOL`, `PATH`, a potem katalogi Windows SDK
(`ProgramFiles(x86)`, `ProgramFiles`, `ProgramW6432`). Podpisywane są
wszystkie pliki `.exe`, `.dll` i `.pyd` w buildzie, a po każdym podpisie
wykonywana jest weryfikacja `signtool verify /pa /all`. Plik `.pfx` powstaje w
katalogu tymczasowym z prawami `0600` i jest usuwany również po błędzie.
Hasło i ścieżka certyfikatu są ukrywane w komunikatach błędów.

## macOS

Wymagane sekrety:

| Sekret | Znaczenie |
| --- | --- |
| `QUICKFILE_MACOS_CERTIFICATE_BASE64` | certyfikat Developer ID Application (`.p12`) w base64 |
| `QUICKFILE_MACOS_CERTIFICATE_PASSWORD` | hasło do `.p12` |
| `QUICKFILE_MACOS_SIGNING_IDENTITY` | pełna nazwa tożsamości, np. `Developer ID Application: Example (TEAM123456)` |
| `QUICKFILE_MACOS_NOTARY_APPLE_ID` | Apple ID użyte do notaryzacji |
| `QUICKFILE_MACOS_NOTARY_PASSWORD` | hasło aplikacji do notaryzacji |
| `QUICKFILE_MACOS_NOTARY_TEAM_ID` | identyfikator zespołu Apple |

Opcjonalne:

| Zmienna | Znaczenie |
| --- | --- |
| `QUICKFILE_MACOS_KEYCHAIN_PASSWORD` | hasło tymczasowego keychainu; domyślnie losowe |
| `QUICKFILE_MACOS_ENTITLEMENTS` | ścieżka do plist z uprawnieniami |

Kolejność operacji:

1. Tymczasowy keychain jest tworzony, odblokowywany i importuje certyfikat z
   prawem użycia przez `codesign`.
2. `codesign --force --deep --options runtime --timestamp` podpisuje pełny
   `QuickFile.app` z plikiem uprawnień `macos_entitlements.plist`. Uprawnienia
   `allow-unsigned-executable-memory` i `disable-library-validation` są
   potrzebne, żeby Python i dołączone moduły działały po włączeniu hardened
   runtime.
3. `codesign --verify --deep --strict` sprawdza podpis.
4. `ditto` pakuje bundle do zipa, `xcrun notarytool submit --wait` czeka na
   wynik Apple, a `xcrun stapler staple` przypina bilet notaryzacji do
   bundla. Na końcu `stapler validate` i `spctl --assess` potwierdzają, że
   Gatekeeper zaakceptuje aplikację.
5. Keychain i plik `.p12` są usuwane również po błędzie. Hasła są ukrywane w
   komunikatach.

Build jest archiwizowany **po** podpisaniu, więc opublikowany `.tar.gz`
zawiera podpis i przypięty bilet notaryzacji.

## Workflow wydania

`.github/workflows/plugin-release.yml` ma w macierzy kolumnę `signing`
(`none`, `windows`, `macos`). Każdy job:

1. buduje binarium,
2. sprawdza konfigurację przez `sign_binary.py --check` (bez sekretów
   wypisuje ostrzeżenie, z sekretami kończy się błędem przy brakach),
3. podpisuje build odpowiednim krokiem z sekretami w `env`,
4. uruchamia smoke test,
5. tworzy archiwum.

Sekrety nigdy nie trafiają do argumentów widocznych w logach bez redakcji;
skrypt czyta je wyłącznie ze środowiska.

## Uruchamianie lokalne

```sh
# Sprawdź, czy sekrety są kompletne (bez podpisywania)
python scripts/package_builder/sign_binary.py --system windows --check

# Podpisz istniejący build
python scripts/package_builder/sign_binary.py \
  --system macos \
  --source dist/QuickFile.app
```

Na Linuksie podpisywanie nie jest potrzebne i skrypt zawsze zwraca sukces.
