# Testy

## Gdzie leżą

Python (pytest + pytest-django): każda aplikacja backendu i każdy worker ma katalog `tests/`
z dwoma poziomami.

```
backend/<aplikacja>/tests/unit/          workers/<worker>/tests/unit/
backend/<aplikacja>/tests/integration/   workers/<worker>/tests/integration/
backend/<aplikacja>/tests/conftest.py    workers/<worker>/tests/factories.py
```

- **`unit/`** – jedna funkcja, klasa albo model w izolacji. Baza przez ORM jest dozwolona,
  usługi zewnętrzne (Orthanc, MinIO, MLflow, LLM) są zastąpione atrapami.
- **`integration/`** – przez endpoint API (`APIClient`), zadanie Celery, migracje albo kilka
  modułów naraz (pipeline, CLI).
- `conftest.py` – fixture'y wspólne dla testów aplikacji; `factories.py` – funkcje budujące dane
  testowe (opisy, serie DICOM, przypadki MAMA-MIA), importowane jawnie.
- Pliki: `test_<moduł albo funkcja>.py`. W backendzie katalogi `tests/` nie mają `__init__.py`
  (aplikacje nie wszystkie są pakietami), więc nazwy plików testów muszą być unikalne w całym
  `backend/`. Workery są pakietami (`workers.<worker>.tests...`), tam `__init__.py` jest wszędzie.

Frontend (vitest): testy leżą obok kodu.

- `xxx.test.ts(x)` – logika, projekt `unit`;
- `xxx.integration.test.tsx` – ekrany i moduły API na atrapie backendu (MSW, nagrane odpowiedzi
  w `frontend/src/test/fixtures`), projekt `integration`.

## Jak uruchomić

```bash
docker compose up -d postgres            # backend i część testów workerów potrzebują bazy
cd backend && pytest                     # backend (konfiguracja: backend/pytest.ini)
pytest workers/extraction                # worker ekstrakcji
pytest workers/segmentation workers/training   # wymagają workers/training/requirements.txt
cd frontend && npm test                  # albo npm run test:unit / test:integration
```

Przydatne: `-k <fragment nazwy>`, `-x` (stop na pierwszym błędzie), `--lf` (tylko ostatnio
nieudane), `--collect-only -q` (policz testy bez uruchamiania).

Na Windowsie 4 testy `workers/training/tests/unit/test_build_nnunet_dataset.py` wymagają
uprawnień do tworzenia symlinków (tryb dewelopera); na Linuxie przechodzą.

CI (`.github/workflows/ci.yml`) uruchamia wszystkie poziomy: `backend-tests` (backend i ekstrakcja),
`ml-worker-tests` (segmentacja i trening, torch na CPU) i `frontend`.

## Co jest przetestowane

Stan na 2026-12-03: **1178 testów** (Python 925, frontend 253). Liczby to testy zebrane przez
pytest / vitest (z parametryzacją).

### Backend (558)

| Obszar | Testy | Co sprawdzają |
|---|---|---|
| `users` – konta, logowanie, hasła | 63 | logowanie i pierwsze logowanie z hasłem tymczasowym, zmiana i reset hasła, tworzenie, edycja i blokowanie kont tylko przez admina, profil, model użytkownika (rola, PWZ) |
| `patients` – badania i opisy | 148 | import archiwum DICOM (walidacja zip: jedno badanie, tylko DICOM), zadania segmentacji i ekstrakcji wysyłane dopiero po zapisie w bazie, dołączanie opisu do badania, ponowne przetwarzanie opisu, usuwanie badania i opisu (badanie zweryfikowane / w trakcie przetwarzania jest chronione, błędy Orthanc i magazynu nie zostawiają niespójności, wpis w audycie bez danych pacjentki), lista badań i pulpit przy niedostępnym Orthanc, uprawnienia ról, klient Orthanc: auth, pobieranie, ścieżki spoza katalogu odrzucone, a każda awaria (brak połączenia, timeout, odrzucone dane logowania, błąd serwera, odpowiedź nie-JSON, brak UID) kończy się nazwanym błędem, nie wyjątkiem `requests` |
| `review` – weryfikacja | 144 | kolejka weryfikacji posortowana po niepewności (nieznana na górze), szczegóły przypadku i wynik ekstrakcji, zatwierdzanie maski i formularza, poprawiona maska jako DICOM SEG (SEG innego badania / nie-SEG odrzucony), cofnięcie zatwierdzenia, formularz ręczny bez opisu, pomiary maski i porównanie z opisem, skan opisu, wpisy w audycie tylko dla rzeczywistych zmian, funkcje pomocnicze formularza |
| `mlops` – wersje modeli | 136 | promocja, odrzucenie (z powodem) i rollback wersji segmentacji, okresy użycia wersji, start treningu, wersje ekstrakcji (szkic, przykłady few-shot ze zweryfikowanych opisów, propozycja, wycofanie, promocja), ekrany modeli i statystyki poprawek, klient MLflow, uprawnienia ról |
| `segmentation` – zatwierdzanie maski | 27 | kto i kiedy zatwierdził, tylko maska czekająca na weryfikację, cofnięcie zatwierdzenia, odpowiedź 409, migracja usuwająca duplikaty wyników |
| `config`, `audit`, `common`, `extraction` | 40 | `/api/health` przy awarii bazy / Orthanc / MLflow, autoryzacja dostępu do DICOMweb według roli, dziennik audytu tylko dla admina, magazyn MinIO (usuwanie plików; brak obiektu → `ObjectNotFound`, brak połączenia / odmowa / brak konfiguracji → `StorageError` z opisem operacji), model i migracja opisów |

### Workery (367)

| Worker | Testy | Co sprawdzają |
|---|---|---|
| ekstrakcja – `unit` | 217 | normalizacja tekstu z OCR, parsowanie odpowiedzi LLM (JSON w tekście, naruszenie schematu), prompt i few-shot, reguły po modelu (węzły chłonne, pola tak/nie, cytaty), kontrola spójności z opisem, niepewność wyniku, dopasowanie cytatów z literówkami OCR, metryki oceny, allow-lista hostów LLM, konfiguracja, zapis eksperymentu bez treści opisu |
| ekstrakcja – `integration` | 74 | pełny pipeline OCR → LLM → reguły (ponowienie po złej odpowiedzi, błąd LLM jako wynik, nie wyjątek), klient HTTP serwera LLM (structured output), zadanie Celery (zapis wyniku, błąd z powodem, ponowienie czyści poprzedni wynik), CLI i ocena na złotym standardzie |
| segmentacja – `unit` | 16 | kolejność kanałów, maska → DICOM SEG → maska bez przesunięć (dwie orientacje serii), SEG z innej fazy / innego badania odrzucony, pomiary (objętość w ml, wymiary w mm, największa część), niepewność z mapy prawdopodobieństwa |
| segmentacja – `integration` | 11 | `segmentation.run` z atrapą Orthanc i modelu: zapis maski jako SEG, pusta maska, odmowa Orthanc → status „Błąd”, ponowne uruchomienie zastępuje poprzedni SEG, zweryfikowana maska nigdy nie jest nadpisana, badanie usunięte w trakcie; konwersja poprawionej maski z przeglądarki |
| trening – `unit` | 49 | manifest MAMA-MIA (brakujące fazy i etykiety), budowa zbioru nnU-Net, metryki Dice i HD95 (puste maski, różna geometria, powtarzalność), `model.json` (odrzuca inną kolejność kanałów, brak etykiety guza, checkpoint pickle, brakujący fold) |

### Frontend (253)

| Obszar | Testy | Co sprawdzają |
|---|---|---|
| `review` | 76 | ekran weryfikacji (kolejka, oczekiwanie na opis, zatwierdzanie), wiersze formularza i zapis poprawek, odczyt godziny i okolicy z opisu |
| `viewer` | 36 | zasięg i wymiary maski, kontur maski na przekroju, eksport DICOM SEG zgodny z czytnikiem workera |
| `studies` | 30 | lista badań i statusy etapów, import (parowanie opisu ze zdjęciami w jedno archiwum), dołączanie opisu |
| `auth` | 22 | logowanie, pierwsze logowanie, wygaśnięcie sesji, dostęp według roli |
| `lesion-overview` | 23 | pomiary maski i porównanie z opisem |
| `models` | 26 | ekran wersji modeli, propozycja i decyzja admina; wersje ekstrakcji: szkic wysyła tylko zmienione pola, usuwanie i dodawanie przykładów few-shot, ręczny wybór modelu, gdy serwer LLM nie odpowiada, błąd zapisu, podgląd przykładów (pola i JSON), odczyt starszego formatu backendu |
| `settings`, `dashboard`, wspólne | 40 | konta i dziennik, zmiana hasła, pulpit, obsługa błędów API, ponawianie zapytań, formaty dat i liczb, tłumaczenia |

### Pokrycie kodu

Pomiar z 2026-12-03 (`pytest --cov`, `vitest --coverage`). Z pomiaru wyłączone są testy, migracje
oraz skrypty danych demo (`seed_demo_data`, `_demo_dicom`), które nie są częścią aplikacji.

- backend + worker ekstrakcji: **93%** (linie i gałęzie);
- frontend: **69,7%** linii, 80,3% gałęzi (bez przeglądarki obrazów `Viewer.tsx`, patrz niżej; w
  `models/extraction.ts` niepokryte są gałęzie trybu `?mock`).

### Wymagania z `docs/architecture-drivers.md`

| Wymaganie | Pokrycie testami |
|---|---|
| P1 – badanie od dodania do weryfikacji | każdy krok osobno (import, segmentacja, ekstrakcja, kolejka, zatwierdzenie, pomiary); **brak testu całego przepływu (E2E)** |
| P2 – nowa wersja modelu | promocja, odrzucenie, rollback, okresy użycia; sam trening jest jeszcze zaślepką i nie ma testów |
| Q1 – prywatność | allow-lista hostów LLM, zapis eksperymentu bez treści opisu, audyt usunięcia bez danych pacjentki; **brak testu „brak danych osobowych w logach”** |
| Q2 – spójność trening–inferencja | jedna kolejność kanałów w treningu i inferencji, `model.json` odrzuca model z inną kolejnością |
| Q3 – niezawodność | każda awaria Orthanc i MinIO kończy się nazwanym błędem (klient Orthanc 100%, magazyn 97% pokrycia), błąd Orthanc / magazynu / LLM daje status z powodem, ponowienie daje jeden wynik, zatwierdzona maska nie jest nadpisana; brak testu restartu workera w trakcie zadania |
| Q4 – kontrolowana zmiana modelu | promocja zamyka okres poprzedniej wersji, wersja w użyciu nie może być odrzucona |
| Q5 – audytowalność | wpisy audytu dla zatwierdzeń, usunięć i decyzji, wersje modeli przy wyniku |
| Q6 – czas do wyniku | brak testów wydajności |

### Czego nie testujemy (świadomie albo jeszcze)

- **Przeglądarka obrazów** (`frontend/src/viewer/Viewer.tsx`, Cornerstone, WebGL) – nie działa w jsdom;
  testowana jest logika masek obok niej.
- **Testy E2E** całej aplikacji w przeglądarce – planowane (Playwright na stosie z atrapami modeli).
- **Prawdziwe modele** – nnU-Net i LLM są w testach zastąpione atrapami; jakość modeli ocenia się
  osobno (`docs/extraction.md`, `workers/training/segmentation/evaluate.py`).
- **Bezpieczeństwo i wydajność** – brak testów limitów zapytań, testów obciążeniowych i testu Q1.
