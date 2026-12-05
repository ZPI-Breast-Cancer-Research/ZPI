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
- **Sesja wygasa** po 60 minutach bez aktywności (`SESSION_IDLE_MINUTES`) i najpóźniej 12 godzin
  po zalogowaniu, także przy ciągłej pracy (`SESSION_MAX_HOURS`, `users/session_timeout.py`).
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
| Bramka nginx | `infra/gateway/shared/` | 10 żądań z hasłem na minutę z adresu (zapas 5), najwyżej 50 połączeń z adresu |
| Backend, adres | `users.views.PasswordThrottle` | 10 prób z hasłem na minutę z adresu (`DEFAULT_THROTTLE_RATES["password"]`) |
| Backend, login | `users/lockout.py` | po 5 złych hasłach login jest zablokowany na 15 minut |

- Blokada loginu działa także dla poprawnego hasła, póki trwa. Obejmuje też formularz pierwszego
  hasła. Liczy się po loginie, nie po koncie, więc nieistniejący login blokuje się tak samo.
  Atakujący może zablokować cudze konto tylko na czas zgadywania, nigdy na stałe. Udane
  logowanie zeruje licznik, a reset hasła przez administratora zdejmuje blokadę.
- Limity dotyczą tylko żądań z hasłem (`signin`, `set-password`, `change-password`). Reszta API
  ma w bramce ogólny limit: 20 żądań na sekundę z adresu, z zapasem 100. Nie obejmuje on
  `/api/auth/orthanc`, o który bramka pyta przy każdej ramce obrazu.
- Odpowiedź po przekroczeniu limitu to 429 z komunikatem po polsku. Przy limicie adresu dochodzi
  nagłówek `Retry-After`.
- Liczniki są w cache Django, w Redisie (`CACHE_URL`), wspólnym dla wszystkich procesów
  backendu. Bez `CACHE_URL` każdy proces liczy osobno; tak jest tylko w testach.

## Obrazy (PACS)

Przeglądarka czyta obrazy z Orthanca przez bramkę (`/dicom-web/`, `/ohif/`), która loguje się do
Orthanca sama, więc przeglądarka nigdy nie dostaje jego hasła. Każde takie żądanie bramka
najpierw sprawdza w backendzie (`/api/auth/orthanc`): potrzebna jest rola z uprawnieniem do
weryfikacji (radiolog, administrator).

Przez bramkę Orthanc jest **tylko do odczytu**:

- tylko metody GET i HEAD, więc nie da się przez nią zapisać ani usunąć badania (STOW, DELETE);
- w `/dicom-web/` tylko badania, serie i instancje (`studies`, `series`, `instances`). Nie ma
  `/dicom-web/servers`, przez które Orthanc wysyła badania do innego PACS-u.

Sprawdzają to obie warstwy, niezależnie od siebie: bramka (`infra/gateway/shared/app.conf.template`,
na znormalizowanej ścieżce, więc `..` i kodowanie `%` nic nie dają) i backend
(`config/views.py`, metoda i adres z nagłówków `X-Original-Method` / `X-Original-URI`).

**Dane w przeglądarce:**

- **Szkice weryfikacji** (niezatwierdzone zmiany formularza i maski) są w IndexedDB przeglądarki,
  przypisane do loginu. Inna osoba zalogowana na tym samym komputerze ich nie widzi, a
  wylogowanie je usuwa. Wygaśnięcie sesji ich nie usuwa: lekarz loguje się ponownie i nie traci
  pracy.
- **Cache zapytań** aplikacji jest czyszczony przy wylogowaniu.
- **Ramki obrazów** zostają w cache dysku przeglądarki do 24 godzin (`Cache-Control: private`),
  żeby ponowne otwarcie badania nie pobierało go od nowa. Wylogowanie ich nie usuwa i aplikacja
  nie może ich usunąć. Dlatego każdy użytkownik powinien mieć na stanowisku własne konto
  systemowe. Na komputerach współdzielonych przez wiele osób z jednego konta warto skrócić ten
  czas w `$dicom_cache_control` w konfiguracji bramki.

## Audyt

Każda nieudana próba logowania trafia do dziennika audytu („Nieudane logowanie”). Blokada loginu
trafia tam jako „Zablokowanie konta”. W dzienniku jest adres klienta z `X-Forwarded-For`
ustawianego przez bramkę, nie adres samej bramki. Ile serwerów pośredniczących dopisuje ten
nagłówek, mówi `TRUSTED_PROXIES`.

## Dane pacjentek w logach

Logi usług i MLflow nie zawierają danych pacjentek (Q1): PESEL-u, nazwisk, treści opisów ani
nazw plików.

- **Kod tych danych nie loguje.** Worker ekstrakcji zapisuje tekst i wynik tylko w bazie. Task
  `extraction.run` zwraca samo podsumowanie (status, liczba prób, czasy), bo Celery wypisuje
  wartość zwracaną do logu. Logi mówią o opisie po jego numerze.
- **Błędy LLM bez treści odpowiedzi.** Serwer LLM może zacytować w błędzie prompt, czyli opis, a
  komunikat błędu trafia do logu i na ekran opisu. Zostaje sam kod HTTP.
- **Nazwa pliku tylko w bazie.** Nazwa pliku ze szpitala często zawiera nazwisko. Klucz w
  magazynie plików to `reports/<uuid>/report.<rozszerzenie>`, a nazwa nadana przy wgraniu jest w
  kolumnie `file_name` i widać ją tylko w aplikacji. Wpis w audycie jej nie zawiera. Opisy wgrane
  wcześniej mają jeszcze nazwę w kluczu.
- **Filtr PESEL-u.** Wszystkie logi backendu i workerów przechodzą przez filtr
  (`common/log_redaction.py`), który zamienia numer z poprawną sumą kontrolną na `[PESEL]`, także
  w tracebackach. To siatka bezpieczeństwa: nazwiska filtr nie rozpozna, więc zasadą zostaje
  nielogowanie danych.
- **MLflow** służy aplikacji tylko jako rejestr modeli (wersje i aliasy); nic z opisów tam nie
  trafia.

Test: `workers/extraction/tests/integration/test_no_patient_data_in_logs.py` przepuszcza przez
task opis z nazwiskiem i PESEL-em (sukces, błąd LLM, nieoczekiwany wyjątek) i sprawdza, że nie ma
ich w logach ani w wartości zwracanej.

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
| `DJANGO_PRODUCTION` | profil produkcyjny | `1` (ustawia go `docker-compose.prod.yml`) |
| `SESSION_IDLE_MINUTES`, `SESSION_MAX_HOURS` | długość sesji | `60` i `12` |
| `GATEWAY_HTTP_PORT`, `GATEWAY_HTTPS_PORT` | porty bramki w produkcji | `80` i `443` |
| `GATEWAY_SERVER_NAME` | nazwa serwera w certyfikacie zastępczym | adres, pod którym działa aplikacja |
| `TRUSTED_PROXIES` | serwery pośredniczące przed backendem | `1` (sama bramka); więcej, jeśli przed bramką stoi np. szpitalny load balancer |

## Profil produkcyjny

`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build` (README,
„Production”).

- **Odmowa startu**: z `DJANGO_PRODUCTION=1` backend i workery nie wstaną z `DJANGO_DEBUG`
  włączonym, z krótkim albo domyślnym `DJANGO_SECRET_KEY`, z domyślnym lub pustym hasłem bazy,
  Orthanca, magazynu plików ani z Redisem bez hasła (`config/production.py`). Błąd wymienia
  wszystko naraz. `seed_demo_data` (konta demo ze znanym hasłem) w ogóle się nie uruchomi.
- **HTTPS**: bramka przyjmuje HTTP tylko po to, żeby przekierować na HTTPS (TLS 1.2 i 1.3).
  Certyfikat szpitala: `infra/gateway/certs/tls.crt` i `tls.key` (poza gitem). Bez nich bramka
  robi certyfikat samopodpisany na 30 dni, z ostrzeżeniem w logu; tylko do testu.
- **Ciasteczka** sesji i CSRF tylko przez HTTPS (`Secure`); Django wie o HTTPS z nagłówka
  `X-Forwarded-Proto` ustawianego przez bramkę.
- **Nagłówki**: `Strict-Transport-Security` (rok), `Content-Security-Policy` na stronach
  aplikacji (tylko własne źródło; WebAssembly i workery przeglądarki DICOM), `X-Frame-Options`,
  `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`. Nagłówki bez CSP są też
  w środowisku deweloperskim.
- **Serwery**: backend na gunicornie (polecenie obrazu), frontend zbudowany do plików i
  serwowany przez nginx w obrazie bramki (`infra/gateway/Dockerfile`); bez serwera Vite i bez
  kodu montowanego z dysku.
- **Bez wyjścia do internetu**: wszystkie usługi poza bramką są tylko w sieciach Dockera
  `internal`, więc nawet przejęty kontener nie wyśle danych na zewnątrz. Modele OCR są w obrazie
  workera ekstrakcji (pobierane przy budowaniu, `fetch_models.py`), LLM działa w kontenerze
  `llm-server`. Internet jest potrzebny tylko do zbudowania obrazów.

## Sieć

Na zewnątrz jest wystawiona tylko bramka (`GATEWAY_HOST_PORT`, w produkcji porty 80 i 443). Baza, Redis, magazyn plików,
Orthanc (także port DICOM 4242), MLflow, backend i serwer frontendu są dostępne wyłącznie w
wewnętrznej sieci Dockera, więc nie da się ominąć logowania aplikacji, łącząc się z nimi
bezpośrednio. Do pracy lokalnej `docker-compose.dev-ports.yml` wystawia je tylko na `127.0.0.1`;
na serwerze ten plik nie jest używany.

W produkcji te usługi nie mają też wyjścia do internetu (sieci `internal`), a CI sprawdza, że
tylko bramka jest w sieci z wyjściem (`infra/checks/production_network.py`).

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

W produkcji połączenie z zewnętrznym adresem z kontenera backendu się nie udaje, np.
`docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend python -c
"import urllib.request; urllib.request.urlopen('https://example.com', timeout=5)"` kończy się
błędem sieci.

## Dalsze prace

Kolejne kroki, w tej kolejności:

1. Osobne konto magazynu plików dla usług zamiast konta administratora; kontenery bez roota.
2. Skanowanie zależności i obrazów w CI.
3. Kopie zapasowe bazy, PACS i magazynu plików, z próbą odtworzenia.
4. Do decyzji z zespołem: anonimizacja DICOM, 2FA dla administratora, audyt odczytu danych.
