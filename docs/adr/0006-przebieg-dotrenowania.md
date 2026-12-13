# 0006. Przebieg dotrenowania: osobny wiersz `TrainingRun`, wersja dopiero po publikacji

Data: 2026-12-04
Status: Proponowana

## Kontekst

P2 (kroki 1–2, ścieżki 1a, 2a, 2b) wymaga, żeby administrator modeli mógł uruchomić dotrenowanie, widział jego stan i szacowany czas, mógł je zatrzymać, a trening zakończony błędem zostawiał powód i nie zmieniał modelu w użyciu.

Stan kodu:
- `POST /api/models/training/start/` wysyła `training.run` ze stałym `training_run_id=1` i zapisuje wpis w dzienniku. Żaden wiersz nie powstaje, więc ekran Modele nie wie, że coś trwa, a przycisk można klikać dowolnie wiele razy;
- frontend woła `POST /api/models/training/stop/`, którego backend nie ma (404);
- `training.run` w `workers/training/tasks.py` to `NotImplementedError`;
- ekran Modele (`segmentation_overview`) pokazuje trwający trening jako `ModelVersion` w statusie `TRAINING`, a epokę, liczbę epok i ETA zawsze jako `null`;
- #150 trzymał stan treningu w `ModelVersion` (`training_progress`, wersja w statusie `TRAINING` tworzona na starcie, `REJECTED` przy błędzie). Zmiana została cofnięta w #151; dobre pomysły z niej (zamrożony zbiór, holdout przypisany na stałe, sprzątanie przebiegów, które przestały dawać znak życia) mają wrócić w nowej pętli;
- ADR 0005: wersja segmentacji istnieje dopiero, gdy jej wagi są opublikowane (`weights_uri`, manifest).

## Rozważane opcje

- **A. Osobny wiersz `TrainingRun`; `ModelVersion` powstaje dopiero przy publikacji wyniku**
  - \+ Zgodne z ADR 0005: w rejestrze nie ma wersji bez wag.
  - \+ Przebieg, który się nie udał, zostaje z powodem i czasem, bez sztucznej wersji `REJECTED` „bez wag”.
  - \+ Jedno miejsce na stan, postęp i heartbeat; `ModelVersion` zostaje opisem wersji.
  - \- Jedna tabela więcej.
- **B. Stan w `ModelVersion` (`TRAINING` → `CANDIDATE`/`REJECTED`), jak w #150**
  - \+ Bez nowej tabeli; ekran Modele już zna status `TRAINING`.
  - \- Wiersz wersji bez wag łamie ADR 0005; pola postępu przydają się tylko w czasie treningu.
  - \- Odrzucona przez bramkę wersja i przerwany trening wyglądają tak samo.

## Decyzja

Wybieramy **opcję A**.

`TrainingRun` (tabela `training_run`, aplikacja `mlops`):
- `module` (na razie tylko `seg`), `status`: `queued` → `running` → `succeeded` | `failed` | `cancelled`;
- `version`: nazwa wersji, którą przebieg opublikuje, ustalona na starcie (`<wersja bazowa>-r<id przebiegu>`, bez bazowej `seg-r<id>`), żeby `model.json` mógł ją dostać przed treningiem;
- `base_version`: wersja `PRODUCTION` w chwili startu (może jej nie być), `result_version`: wersja opublikowana na końcu;
- `requested_by`, `trigger` (`manual` | `scheduled`), `celery_task_id`;
- `created_at`, `started_at`, `finished_at`, `heartbeat_at`, `epoch`, `epochs`, `error`.

Zasady:
1. **Jeden aktywny przebieg na moduł.** Częściowy unikalny indeks na `module` dla `queued` i `running`; drugi start w tej samej chwili kończy się odmową z bazy, nie tylko z warunku w widoku.
2. **Start** (`POST /api/models/training/start/`, uprawnienie `proposeModels`): odmowa `409` z kodem, gdy trwa przebieg, gdy wersja czeka na decyzję (`NEW` po publikacji albo `CANDIDATE`) albo gdy nowych poprawek jest mniej niż `RETRAIN_THRESHOLD`. Inaczej powstaje przebieg `queued`, a `training.run(training_run_id)` idzie do kolejki **po commicie**, z `task_id` zapisanym w wierszu.
3. **Worker** ustawia `running` i `started_at`, co epokę `epoch`, `epochs` i `heartbeat_at`, na końcu `succeeded` z `result_version` albo `failed` z powodem. Te zapisy idą przez funkcje w `backend/mlops/training_runs.py`, żeby worker nie znał pól.
4. **Stop** (`POST /api/models/training/stop/`): przebieg `queued` lub `running` → `cancelled`, zadanie Celery odwołane (`revoke(terminate=True)`), wpis `training_stopped` w dzienniku.
5. **Przebieg bez znaku życia**: `running` bez heartbeatu dłużej niż `RETRAIN_STALE_MINUTES` (domyślnie 60) jest oznaczany `failed` („brak heartbeatu”) przy odczycie ekranu Modele i przy próbie startu. Bez osobnego harmonogramu.
6. **Ekran Modele**: `training.run` z aktywnego przebiegu (wersja, epoka, liczba epok, ETA z tempa dotychczasowych epok, `canStop`); `canStart` według tych samych reguł co start; ostatni nieudany przebieg z powodem (P2 2a).

Poza tą decyzją (osobny ADR): które badania trafiają do treningu i do szpitalnego zbioru testowego, domieszka MAMA-MIA, sam fine-tuning, bramka jakości, nocne okno i harmonogram. Do czasu ich wdrożenia `training.run` ustawia przebieg na `running` i kończy go `failed` z powodem „dotrenowanie nie jest jeszcze zaimplementowane”, więc przycisk na ekranie nie zostawia niczego w zawieszeniu.

Kryteria akceptacji (testy):
- start przy wystarczającej liczbie poprawek → przebieg `queued`, zadanie z jego id w kolejce po commicie, wpis w dzienniku;
- start, gdy przebieg trwa albo wersja czeka na decyzję, albo poprawek jest za mało → `409` z kodem, nic nie powstaje;
- dwa aktywne przebiegi jednego modułu → baza odrzuca drugi;
- stop trwającego przebiegu → `cancelled`, zadanie odwołane, wpis w dzienniku; stop bez przebiegu → `409`;
- przebieg `running` bez heartbeatu dłużej niż limit → `failed` przy następnym odczycie ekranu Modele, start znów możliwy;
- worker: postęp epok widoczny na ekranie Modele z ETA; błąd → `failed` z powodem, model w użyciu bez zmian.

## Konsekwencje

- Ekran Modele dostaje prawdziwy stan treningu; przycisk start przestaje wysyłać `training_run_id=1`.
- Status `ModelVersion.TRAINING` nie jest już ustawiany; zostaje w modelu dla starych danych, do usunięcia razem z pętlą.
- Pole `ModelVersion.celery_task_id` przestaje być potrzebne (zadanie należy do przebiegu); do usunięcia osobno.
- Sprzątanie przebiegów przy odczycie oznacza, że bez otwierania ekranu Modele zawieszony przebieg wisi w bazie; nic jednak od niego nie zależy poza blokadą kolejnego startu, która też go sprząta.
