# Bezpieczeństwo aplikacji

Jak aplikacja chroni konta i dane pacjentek, co trzeba ustawić przy wdrożeniu i co jest jeszcze do
zrobienia. Wymaganie, z którego to wynika: Q1 w [architecture-drivers.md](architecture-drivers.md).

## Konta i logowanie

- **Sesja w ciasteczku** `HttpOnly` (Django), nie token w `localStorage`. Żądania zmieniające dane
  wymagają tokenu CSRF. API przyjmuje tylko sesję; Basic Auth jest wyłączone
  (`common/authentication.py`).
- **Domyślnie wszystko wymaga logowania** (`DEFAULT_PERMISSION_CLASSES = IsAuthenticated`). Widok
  otwarty dla wszystkich mówi to sam (`AllowAny`): logowanie, pierwsze hasło, wylogowanie,
  `/api/health`. Brak sesji to zawsze 401, brak uprawnienia roli to 403
  (`users/permissions.py`).
- **Pierwsze logowanie**: administrator zakłada konto albo resetuje hasło i przekazuje hasło
  tymczasowe (losowane przez `secrets`). Własne hasło da się ustawić tylko z tym hasłem
  tymczasowym i tylko na koncie, które czeka na pierwsze logowanie. Zły login i złe hasło
  tymczasowe dostają tę samą odpowiedź, więc formularz nie zdradza, jakie loginy istnieją.
- **Siła hasła**: `AUTH_PASSWORD_VALIDATORS` przy pierwszym haśle i przy zmianie hasła, czyli
  co najmniej 12 znaków, nie popularne, nie same cyfry, niepodobne do loginu. Nowe hasło musi
  różnić się od tymczasowego.

## Przesyłane pliki

Jeden przesłany plik nie może zapchać pamięci ani dysku serwera. Limity są w dwóch miejscach:
w bramce (`client_max_body_size` osobno dla każdej ścieżki) i w backendzie
(`common/uploads.py`), który działa też bez bramki.

| Co | Gdzie | Limit |
|---|---|---|
| Badanie (ZIP) | `/api/studies/import/` | 2 GB; po rozpakowaniu najwyżej 20 000 plików i 8 GB |
| Plik opisu | import i `/attach-report/` | 20 MB |
| Poprawiona maska (DICOM SEG) | `/approve-mask/` | 200 MB |
| Reszta API | wszędzie indziej | 2 MB |

- Ponad limit odpowiedzią jest 413 z komunikatem po polsku (`code: too_large`).
- Limit po rozpakowaniu chroni przed „bombą ZIP” (mały plik, który rozpakowany ma gigabajty).
  Liczy się go z rozmiarów zapisanych w katalogu archiwum, bez rozpakowywania; Orthanc
  dostaje tylko archiwum, które go spełnia.
- Archiwum nie jest wczytywane w całości do pamięci: Django trzyma duży plik na dysku, a
  backend czyta go po kawałku i przesyła do Orthanca strumieniowo.
- Plik opisu musi zaczynać się tak, jak jego typ (JPEG, PNG); plik `.txt` nie może zawierać
  bajtów zerowych. Samo rozszerzenie nie wystarcza.

## Zgadywanie haseł

Trzy warstwy, każda działa bez pozostałych:

| Warstwa | Gdzie | Limit |
|---|---|---|
| Bramka nginx | `infra/gateway/default.conf.template` | 10 żądań z hasłem na minutę z adresu (zapas 5), najwyżej 50 połączeń z adresu |
| Backend, adres | `users.views.PasswordThrottle` | 10 prób z hasłem na minutę z adresu (`DEFAULT_THROTTLE_RATES["password"]`) |
| Backend, login | `users/lockout.py` | po 5 złych hasłach login jest zablokowany na 15 minut |

- Blokada loginu działa także dla poprawnego hasła, póki trwa. Obejmuje też formularz pierwszego
  hasła. Liczy się po loginie, nie po koncie, więc nieistniejący login blokuje się tak samo.
  Atakujący może zablokować cudze konto tylko na czas zgadywania, nigdy na stałe. Udane
  logowanie zeruje licznik, a reset hasła przez administratora zdejmuje blokadę.
- Limity dotyczą tylko żądań z hasłem (`signin`, `set-password`, `change-password`). Przeglądarka
  DICOM pyta `/api/auth/orthanc` o każdą ramkę, więc ogólny limit zapytań zepsułby podgląd.
- Odpowiedź po przekroczeniu limitu to 429 z komunikatem po polsku. Przy limicie adresu dochodzi
  nagłówek `Retry-After`.
- Liczniki są w cache Django, w Redisie (`CACHE_URL`), wspólnym dla wszystkich procesów
  backendu. Bez `CACHE_URL` każdy proces liczy osobno; tak jest tylko w testach.

## Audyt

Każda nieudana próba logowania trafia do dziennika audytu („Nieudane logowanie”). Blokada loginu
trafia tam jako „Zablokowanie konta”. W dzienniku jest adres klienta z `X-Forwarded-For`
ustawianego przez bramkę, nie adres samej bramki. Ile serwerów pośredniczących dopisuje ten
nagłówek, mówi `TRUSTED_PROXIES`.

## Ustawienia przy wdrożeniu

| Zmienna | Co | Wartość |
|---|---|---|
| `DJANGO_SECRET_KEY` | klucz podpisu sesji | długi, losowy, inny na każdym wdrożeniu |
| `DJANGO_DEBUG` | tryb deweloperski | `0` |
| `CACHE_URL` | cache backendu | `redis://redis:6379/1` (w `docker-compose.yml` domyślnie) |
| `TRUSTED_PROXIES` | serwery pośredniczące przed backendem | `1` (sama bramka); więcej, jeśli przed bramką stoi np. szpitalny load balancer |

Dostęp z zewnątrz tylko przez bramkę: inne porty z `docker-compose.yml` służą do pracy lokalnej
i nie powinny być osiągalne z sieci szpitala.

## Sprawdzenie

```
cd backend && pytest users        # m.in. tests/integration/test_brute_force.py, test_passwords.py
```

Na działającej aplikacji kilka złych haseł pod rząd na jeden login daje 401, potem 429. W
dzienniku audytu widać próby i blokadę.

## Dalsze prace

Kolejne kroki, w tej kolejności:

1. Usługi pomocnicze (baza, kolejka, magazyn plików, PACS, rejestr modeli) dostępne tylko w
   wewnętrznej sieci Dockera, z własnymi hasłami; kontenery bez roota.
2. Brak danych pacjentek (PESEL, nazwiska, treść opisów, nazwy plików) w logach usług i w MLflow,
   z testem, którego wymaga Q1.
3. Dane pacjentek i opisy widoczne tylko dla ról, które ich potrzebują; DICOMweb przez bramkę
   tylko do odczytu; dane w przeglądarce czyszczone przy wylogowaniu.
4. Limity rozmiaru i sprawdzanie zawartości przesyłanych plików.
5. Profil produkcyjny: TLS, bezpieczne ciasteczka, krótsze sesje, nagłówki bezpieczeństwa (CSP),
   serwer aplikacji zamiast serwera deweloperskiego, odmowa startu z domyślnymi sekretami.
6. Skanowanie zależności i obrazów w CI.
7. Kopie zapasowe bazy, PACS i magazynu plików, z próbą odtworzenia.
8. Do decyzji z zespołem: anonimizacja DICOM, 2FA dla administratora, audyt odczytu danych.
