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

## Konfiguracja od zera na Linuksie

Certyfikaty i klucze generuj poza repozytorium, w katalogu z uprawnieniami
`0700`. Nigdy nie commituj plików `.key`, `.pfx`, `.p12` ani ich wersji
base64. Pliki robocze usuń po wyeksportowaniu certyfikatu, a kopię zapasową
klucza przechowuj w menedżerze haseł lub sejfie offline. Do repozytorium trafiają
wyłącznie sekrety GitHub Actions.

Dla każdej platformy obowiązuje zasada „wszystko albo nic”: komplet sekretów
włącza podpisywanie, brak wszystkich pozostawia build niepodpisany, a częściowy
komplet przerywa wydanie błędem.

### Windows: certyfikat Code Signing

Potrzebny jest certyfikat **Code Signing** od zaufanego urzędu certyfikacji.
Typ OV wystarcza technicznie (EV daje szybszą reputację SmartScreen).
Od 2023 r. urzędy certyfikacji wymagają zwykle przechowywania klucza
prywatnego w tokenie, module HSM lub usłudze chmurowej. Obecny workflow
oczekuje pliku `.pfx`, więc jeśli urząd certyfikacji oferuje wyłącznie
podpisywanie w chmurze, trzeba będzie najpierw dostosować sposób podpisywania
w workflow; same sekrety nie wystarczą.

Utwórz katalog roboczy i wygeneruj klucz oraz żądanie certyfikatu (CSR):

```sh
umask 077
mkdir -p ~/secure/quickfile-signing/windows
cd ~/secure/quickfile-signing/windows

openssl req -new -newkey rsa:3072 -nodes \
  -keyout quickfile-windows.key \
  -out quickfile-windows.csr \
  -subj "/C=PL/O=NAZWA_FIRMY/CN=NAZWA_FIRMY"
```

Dane w `-subj` muszą odpowiadać danym organizacji weryfikowanym przez urząd
certyfikacji. Wyślij `quickfile-windows.csr` do urzędu i po zatwierdzeniu
pobierz certyfikat oraz łańcuch pośredni. Jeśli pliki są w formacie DER,
przekonwertuj je do PEM:

```sh
openssl x509 -inform DER -in quickfile-windows.cer -out quickfile-windows.pem
```

Jeśli łańcuch pośredni jest w formacie PKCS#7 (`.p7b`):

```sh
openssl pkcs7 -in chain.p7b -print_certs -out chain.pem
```

Zbuduj plik `.pfx` z klucza, certyfikatu i łańcucha:

```sh
openssl pkcs12 -export \
  -inkey quickfile-windows.key \
  -in quickfile-windows.pem \
  -certfile chain.pem \
  -name "QuickFile Code Signing" \
  -out quickfile-windows.pfx
```

Ustaw silne, unikalne hasło do `.pfx`. Następnie zakoduj plik w base64:

```sh
base64 -w0 quickfile-windows.pfx > quickfile-windows.pfx.b64
```

Sekrety do dodania w repozytorium:

* `QUICKFILE_WINDOWS_CERTIFICATE_BASE64` — zawartość `quickfile-windows.pfx.b64`,
* `QUICKFILE_WINDOWS_CERTIFICATE_PASSWORD` — hasło do `.pfx`.

Po zbudowaniu `.pfx` usuń z katalogu roboczego `quickfile-windows.key` oraz
`quickfile-windows.pfx`, zachowując ich bezpieczną kopię poza repozytorium.

### macOS: Developer ID Application i notaryzacja

Do podpisania i notaryzacji potrzebne jest aktywne konto **Apple Developer
Program**. Certyfikat **Developer ID Application** wydaje Apple na podstawie
CSR wygenerowanego na Linuksie:

```sh
umask 077
mkdir -p ~/secure/quickfile-signing/macos
cd ~/secure/quickfile-signing/macos

openssl req -new -newkey rsa:2048 -nodes \
  -keyout quickfile-macos.key \
  -out quickfile-macos.csr \
  -subj "/C=PL/O=NAZWA/CN=QuickFile Developer ID"
```

W portalu `developer.apple.com/account` wejdź w **Certificates, Identifiers &
Profiles → Certificates**, wybierz **+**, następnie **Developer ID
Application** i wgraj `quickfile-macos.csr`. Pobrany certyfikat zapisz jako
`developerID_application.cer`. Ze strony
`https://www.apple.com/certificateauthority/` pobierz certyfikat pośredni
Apple Developer ID (zwykle `DeveloperIDG2CA.cer`). Przekonwertuj oba pliki do
PEM:

```sh
openssl x509 -inform DER -in developerID_application.cer \
  -out developerID_application.pem
openssl x509 -inform DER -in DeveloperIDG2CA.cer \
  -out DeveloperIDG2CA.pem
```

Zbuduj plik `.p12`:

```sh
openssl pkcs12 -export \
  -inkey quickfile-macos.key \
  -in developerID_application.pem \
  -certfile DeveloperIDG2CA.pem \
  -name "Developer ID Application" \
  -out quickfile-macos.p12
```

Ustaw silne hasło do `.p12` i zakoduj plik w base64:

```sh
base64 -w0 quickfile-macos.p12 > quickfile-macos.p12.b64
```

Pełną nazwę tożsamości do sekretu `QUICKFILE_MACOS_SIGNING_IDENTITY` odczytaj
z certyfikatu:

```sh
openssl x509 -in developerID_application.pem -noout -subject
```

Skopiuj wartość pola `CN`, np.
`Developer ID Application: Example (TEAM123456)`. Identyfikator zespołu
(`TEAM123456`) znajdziesz także w **Membership Details** konta Apple Developer.

Do notaryzacji potrzebne jest **hasło aplikacji** wygenerowane w
`appleid.apple.com` (Sign-In and Security → App-Specific Passwords), a nie
zwykłe hasło Apple ID. Obecny skrypt używa logowania Apple ID przez
`notarytool`; obsługa kluczy App Store Connect API nie jest zaimplementowana.

Sekrety do dodania w repozytorium:

* `QUICKFILE_MACOS_CERTIFICATE_BASE64` — zawartość `quickfile-macos.p12.b64`,
* `QUICKFILE_MACOS_CERTIFICATE_PASSWORD` — hasło do `.p12`,
* `QUICKFILE_MACOS_SIGNING_IDENTITY` — pełne `CN` certyfikatu,
* `QUICKFILE_MACOS_NOTARY_APPLE_ID` — Apple ID,
* `QUICKFILE_MACOS_NOTARY_PASSWORD` — hasło aplikacji do notaryzacji,
* `QUICKFILE_MACOS_NOTARY_TEAM_ID` — identyfikator zespołu Apple.

Po zbudowaniu `.p12` usuń z katalogu roboczego `quickfile-macos.key` oraz
`quickfile-macos.p12`, zachowując ich bezpieczną kopię poza repozytorium.

### Dodanie sekretów do GitHub Actions

Sekrety dodaj przez **Settings → Secrets and variables → Actions → New
repository secret** albo poleceniem `gh`. Dla haseł użyj `gh secret set NAZWA`
bez `--body`, żeby wartość nie trafiła do historii poleceń:

```sh
# Windows
gh secret set QUICKFILE_WINDOWS_CERTIFICATE_BASE64 < quickfile-windows.pfx.b64
gh secret set QUICKFILE_WINDOWS_CERTIFICATE_PASSWORD

# macOS
gh secret set QUICKFILE_MACOS_CERTIFICATE_BASE64 < quickfile-macos.p12.b64
gh secret set QUICKFILE_MACOS_CERTIFICATE_PASSWORD
gh secret set QUICKFILE_MACOS_SIGNING_IDENTITY --body "Developer ID Application: Example (TEAM123456)"
gh secret set QUICKFILE_MACOS_NOTARY_APPLE_ID --body "twoj-email@example.com"
gh secret set QUICKFILE_MACOS_NOTARY_PASSWORD
gh secret set QUICKFILE_MACOS_NOTARY_TEAM_ID --body "TEAM123456"
```

Zmienne opcjonalne z tabel powyżej (`QUICKFILE_WINDOWS_TIMESTAMP_URL`,
`QUICKFILE_SIGNTOOL`, `QUICKFILE_MACOS_KEYCHAIN_PASSWORD`,
`QUICKFILE_MACOS_ENTITLEMENTS`) są czytane przez sam skrypt, ale workflow
wydania nie przekazuje ich do środowiska joba. W praktyce używany jest domyślny
znacznik czasu DigiCert, plik `scripts/package_builder/macos_entitlements.plist`
oraz losowe hasło tymczasowego keychainu. Dodanie tych zmiennych jako sekretów
GitHub bez rozszerzenia workflow nie zmieni zachowania.

### Weryfikacja konfiguracji

Sprawdź, czy pliki base64 dają się zdekodować:

```sh
base64 -d quickfile-windows.pfx.b64 > /dev/null
base64 -d quickfile-macos.p12.b64 > /dev/null
```

Na Linuksie można zweryfikować komplet sekretów macOS bez wysyłania czegokolwiek
do sieci:

```sh
QUICKFILE_MACOS_CERTIFICATE_BASE64="$(cat quickfile-macos.p12.b64)" \
QUICKFILE_MACOS_CERTIFICATE_PASSWORD="..." \
QUICKFILE_MACOS_SIGNING_IDENTITY="Developer ID Application: Example (TEAM123456)" \
QUICKFILE_MACOS_NOTARY_APPLE_ID="twoj-email@example.com" \
QUICKFILE_MACOS_NOTARY_PASSWORD="..." \
QUICKFILE_MACOS_NOTARY_TEAM_ID="TEAM123456" \
python scripts/package_builder/sign_binary.py --system macos --check
```

Pełny test Windows wymaga `signtool`, więc `--check` dla tej platformy wykonuje
się na runnerze `windows-latest` w workflow wydania. Podczas wydania workflow:

* na Windows podpisuje każdy plik `.exe`, `.dll` i `.pyd` i weryfikuje go
  przez `signtool verify /pa /all`,
* na macOS podpisuje `QuickFile.app`, weryfikuje podpis przez
  `codesign --verify`, czeka na notaryzację `notarytool`, przypina bilet
  `stapler staple` i sprawdza akceptację przez `spctl --assess`,
* uruchamia test startowy binarium dopiero po podpisaniu.

Jeśli sekret wycieknie, unieważnij certyfikat u wystawcy (lub w Apple Developer
Portal), wygeneruj nową parę klucz–CSR i zaktualizuj sekrety repozytorium.

## Uruchamianie lokalne

```sh
# Sprawdź, czy sekrety są kompletne (bez podpisywania)
python scripts/package_builder/sign_binary.py --system windows --check

# Podpisz istniejący build
python scripts/package_builder/sign_binary.py \
  --system macos \
  --source dist/QuickFile.app
```

Na Linuksie podpisywanie binariów nie jest wymagane: `--system linux` i
`--system none` kończą się sukcesem. `--system windows` wymaga obecności
`signtool`, więc jego pełne sprawdzenie należy wykonać na systemie Windows lub
w runnerze CI.
