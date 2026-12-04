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
