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
| `REDIS_PASSWORD` | hasło Redisa (kolejka zadań i cache) | długie, losowe; to samo w `CELERY_BROKER_URL` i `CACHE_URL` |
| `CELERY_BROKER_URL` | kolejka zadań | `redis://:<hasło>@redis:6379/0` |
| `CACHE_URL` | cache backendu | `redis://:<hasło>@redis:6379/1` |
| `ORTHANC_USER`, `ORTHANC_PASSWORD` | jedyne konto Orthanca | własny login i długie hasło |
| `ORTHANC_GATEWAY_AUTH` | to samo konto dla bramki | base64 z `login:hasło` |
| `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | baza i magazyn plików | długie, losowe |
| `TRUSTED_PROXIES` | serwery pośredniczące przed backendem | `1` (sama bramka); więcej, jeśli przed bramką stoi np. szpitalny load balancer |

## Sieć

Na zewnątrz jest wystawiona tylko bramka (`GATEWAY_HOST_PORT`). Baza, Redis, magazyn plików,
Orthanc (także port DICOM 4242), MLflow, backend i serwer frontendu są dostępne wyłącznie w
wewnętrznej sieci Dockera, więc nie da się ominąć logowania aplikacji, łącząc się z nimi
bezpośrednio. Do pracy lokalnej `docker-compose.dev-ports.yml` wystawia je tylko na `127.0.0.1`;
na serwerze ten plik nie jest używany.

Docker compose nie uruchomi się bez `REDIS_PASSWORD`, `ORTHANC_USER`, `ORTHANC_PASSWORD` i
`CACHE_URL`. Wartości z `.env.example` są przykładowe i każde wdrożenie ustawia własne.

## Sprawdzenie

```
cd backend && pytest users        # m.in. tests/integration/test_brute_force.py, test_passwords.py
```

Na działającej aplikacji kilka złych haseł pod rząd na jeden login daje 401, potem 429. W
dzienniku audytu widać próby i blokadę.

`docker compose ps` pokazuje opublikowany tylko port bramki, a `redis-cli ping` w kontenerze
Redisa bez hasła kończy się `NOAUTH`.

## Dalsze prace

Kolejne kroki, w tej kolejności:

1. Osobne konto magazynu plików dla usług zamiast konta administratora; kontenery bez roota.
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
