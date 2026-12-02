# Active learning modelu segmentacji

Data: 2026-12-01

Jak model segmentacji uczy się na poprawkach radiologów: który przypadek trafia do recenzji
najpierw, kiedy rusza trening, na czym się uczy, jak kandydat jest oceniany i jak trafia do
użycia. Opis dotyczy kodu w `backend/mlops/retraining.py`, `workers/training/` i
`workers/segmentation/tasks.py`.

## Pętla w skrócie

```
segmentation.run ── niepewność ──► kolejka Weryfikacji (najmniej pewne pierwsze)
       ▲                                        │ radiolog zatwierdza / poprawia
       │                                        ▼
  promote (człowiek)          SegmentationResult APPROVED / CORRECTED + accepted_path
       ▲                                        │
       │                                        ▼
 CANDIDATE ◄── bramka jakości ◄── trening ◄── training.check (co noc) / przycisk
       │                                   (gdy ≥ RETRAIN_THRESHOLD nowych poprawek)
       └─► REJECTED (automatycznie, z powodem)
```

Automatycznie dzieje się wszystko poza wdrożeniem: trening startuje sam, a zły kandydat jest
odrzucany sam. **Nowa wersja nigdy nie trafia do użycia bez decyzji człowieka**
(`manageModels`, ekran Modele). Jeśli fine-tune nic nie poprawi, nic się nie stanie: kandydat
zostanie odrzucony albo nie zostanie zatwierdzony, a model w użyciu pozostaje ten sam.

## 1. Wybór przypadków do recenzji (uncertainty sampling)

- `segmentation.run` liczy `uncertainty`: średnią entropię binarną (w bitach, 0..1) wokseli, którym
  model daje p > 0.05 bycia guzem (`_calculate_uncertainty`). Pewny rdzeń (p≈0.99) daje ok. 0.08,
  niejednoznaczny brzeg (p≈0.5) podnosi wynik do 1.
- Gdy żaden woksel nie przekracza 0.05 (model nic nie znalazł) albo pliku nie da się odczytać,
  wynik jest `None` („nieznana”), a przypadek trafia na **samą górę** kolejki. W MAMA-MIA każde
  badanie ma zmianę, więc pusta maska jest podejrzana.
- Kolejka (`backend/review/views.py`, `review_queue`) sortuje malejąco po niepewności. Badanie bez
  segmentacji używa niepewności ekstrakcji: obie są w 0..1, ale mierzą co innego (otwarty punkt
  poniżej).

## 2. Kiedy rusza trening

`mlops/retraining.py`, wywoływane przez:

- **co noc** zadanie `training.check` o `RETRAIN_HOUR` (Celery beat, usługa `scheduler`);
- **ręcznie** `POST /api/models/training/start/` (przycisk na ekranie Modele, uprawnienie
  `proposeModels`).

Obie drogi przechodzą przez `retraining.start` i te same warunki (`refusal`):

| Warunek | Kod odmowy (API 409) |
|---|---|
| Żadna wersja nie jest w `TRAINING` ani `CANDIDATE` | `busy` |
| Co najmniej `RETRAIN_THRESHOLD` **nowych poprawek** | `not_enough_data` |
| Żaden przebieg nie przerwał się w ciągu `RETRAIN_RETRY_HOURS` | `recent_failure` |

**Nowa poprawka** to `SegmentationResult` w statusie `CORRECTED` z gotowym `accepted_path`
(konwersja SEG → NIfTI zakończona), którego nie ma w żadnym `TrainingCase`. Zatwierdzenia bez
zmian (`APPROVED`) trafiają do treningu, ale nie liczą się do progu, bo niewiele uczą.

`RETRAIN_AUTO=False` wyłącza start nocny; zostaje tylko przycisk.

Dwa starty naraz wyklucza blokada `pg_advisory_xact_lock` w `start`. Przebieg, którego worker
przestał raportować postęp przez `RETRAIN_STALE_HOURS` (np. kontener zrestartowany), kończy
`reap_stale` przy następnym sprawdzeniu nocnym, więc pętla nie stoi w miejscu.

## 3. Na czym się uczy: migawka danych

`start` w jednej transakcji:

1. tworzy `ModelVersion` (`seg`, `dce3-al`, kolejny numer `1.1.0`, `1.2.0`, …) w `TRAINING`;
2. zapisuje **wszystkie** zweryfikowane maski (nie tylko nowe) jako `TrainingCase` z rolą i
   ścieżką maski z tej chwili. Późniejsze ponowne otwarcie przypadku nie zmienia tego, na czym
   wersja się uczyła;
3. po commicie kolejkuje `training.run(version_id)` z `celery_task_id` zapisanym w wersji.

**Holdout:** rola wynika z hasha numeru badania (`role`, `RETRAIN_HOLDOUT_PCT` = 20%). Badanie,
które raz trafiło do holdoutu, jest w nim zawsze, więc żadna późniejsza wersja nie trenuje na
przypadkach, na których oceniano wcześniejsze. Holdout rośnie z każdą wersją.

**Fine-tune czy od zera:** domyślnie fine-tune z wag wersji w użyciu (`base_version`). Co
`RETRAIN_FULL_EVERY` (3) wersje trening idzie od zera (`base_version` puste), żeby nie
kumulować dryfu kolejnych fine-tune: pełny 1.0.0 → fine-tune 1.1.0 → fine-tune 1.2.0 → pełny 1.3.0.

## 4. Trening (`workers/training/segmentation/retrain.py`, GPU)

1. **Eksport** (`export_case`): dla każdego `TrainingCase` pobiera badanie z Orthanca,
   konwertuje je tak jak przy inferencji (`convert_study`, kanały `pre/post1/post2`), pobiera
   maskę z bucketu `masks` i sprawdza, czy leży na siatce obrazu. Przypadek, którego nie da się
   użyć, jest pomijany i wypisany w `metrics.skipped`.
2. **Dataset** (`al_dataset.build`): `Dataset<600+id>_DCE3AL` w `nnUNet_raw`:
   - przypadki treningowe MAMA-MIA (dowiązania, jak w Dataset501): model dalej widzi dane
     bazowe, co chroni przed zapominaniem;
   - przypadki aplikacji z rolą `train`, każdy `RETRAIN_OVERSAMPLE` razy (nnU-Net losuje
     przypadki równomiernie; 50 przypadków na ~1000 prawie nie ruszyłoby wag);
   - holdout aplikacji tylko w `imagesTs`/`labelsTs`;
   - `splits_final.json`: fold 0 waliduje na przypadkach walidacyjnych folda 0 z Dataset501,
     na których pierwszy model też się nie uczył; zbiór frozen test nie jest używany.
3. **Preprocessing** (`finetune.preprocess`): fingerprint, plany przeniesione z Dataset501
   (ta sama sieć co w modelu w użyciu, warunek fine-tune), preprocessing `3d_fullres`.
4. **Trening** (`finetune.train`): fold 0, `RETRAIN_FINETUNE_EPOCHS` (50) epok z LR
   `RETRAIN_FINETUNE_LR` (1e-3, dziesięć razy mniej niż domyślny, żeby nie zniszczyć wyuczonych
   wag na starcie) z wag bazowych, albo `RETRAIN_FULL_EPOCHS`/`RETRAIN_FULL_LR` od zera. Po
   każdej epoce worker zapisuje `training_progress` (epoka, ETA), a ekran Modele je pokazuje.
5. **Eksport modelu** (`finetune.export`): `SEGMENTATION_MODELS_ROOT/<wersja>/` z `model.json`,
   planami i `fold_0/checkpoint_final.pth`, ścieżka w `ModelVersion.weights_path`.

Trener zmienia tylko liczbę epok i LR, nie sieć. Przedstawia się w checkpoincie jako
`nnUNetTrainer`, bo nnU-Net przy inferencji szuka klasy trenera tylko wśród własnych. Dzięki temu
nowy model ładuje się tak jak każdy inny.

## 5. Bramka jakości (`gate.py`)

Kandydat i wersja w użyciu predykują **te same** przypadki, przez ten sam adapter co w
produkcji (`get_segmentation_model`). Dice liczy `evaluate.py`. Porównanie jest parami (różnica
Dice dla każdego przypadku, średnia i 95% przedział z bootstrapu):

| Zbiór | Odrzuca, gdy |
|---|---|
| walidacja MAMA-MIA (fold 0) | średni Dice spada o więcej niż `RETRAIN_MAX_DROP` (0.02): zapominanie |
| holdout aplikacji | średni Dice spada o więcej niż `RETRAIN_APP_MARGIN` (0.02) **albo** cały przedział < 0 |
| holdout < `RETRAIN_MIN_HOLDOUT` (5) | nie ocenia, tylko odnotowuje |

Reguła brzmi „nie gorzej”, nie „lepiej”. Kilkanaście przypadków w holdoucie nie udowodni
poprawy: różnica Dice między przypadkami jest rzędu 0.3, więc zysk 0.02 ginie w szumie. Gdy
przedział jest cały powyżej zera, w powodzie pojawia się „istotnie lepszy”.

Wynik:

- **przeszedł** → `CANDIDATE`; w `metrics` są `dice`/`hd95` (MAMA-MIA), `dice_app` i
  `comparison` (oba zbiory, wersja odniesienia, uwagi), a ekran Modele pokazuje je w `comparison`;
- **nie przeszedł** → `REJECTED` z powodem „Odrzucony automatycznie: …”; dane są zużyte, więc
  następny trening czeka na kolejne `RETRAIN_THRESHOLD` poprawek;
- **przebieg się przerwał** (wyjątek) → `REJECTED` z powodem „Trening przerwany: …”, bez
  `trained_at`. `TrainingCase` są usuwane, więc poprawki wracają do puli, a następna próba
  odbywa się po `RETRAIN_RETRY_HOURS`.

## 6. Wdrożenie i wycofanie

- Promote / reject / rollback to istniejące akcje na ekranie Modele (`mlops/views.py`).
- `segmentation.run` przy każdym badaniu bierze wagi wersji `PRODUCTION` (`_model_dir`):
  `weights_path` albo `SEGMENTATION_MODEL_DIR` dla pierwszego modelu, który nie ma własnego
  folderu. Zatwierdzona wersja działa od następnego badania, bez restartu; poprzednia jest
  usuwana z pamięci GPU.
- Rollback działa od ręki, bo wagi każdej wersji zostają w `SEGMENTATION_MODELS_ROOT`.
- Maski już policzone starym modelem zostają, jakie są (z `model` wskazującym ich wersję).

## Dane

| Tabela / pole | Znaczenie |
|---|---|
| `training_case` | maska użyta przez wersję: `role` (`train`/`holdout`), `label_path`, `corrected` |
| `module_version.base_version` | z czyich wag dostrajano; puste dla pełnego treningu |
| `module_version.weights_path` | folder z wagami; puste = `SEGMENTATION_MODEL_DIR` |
| `module_version.training_progress` | `stage`, `epoch`, `epochs`, `eta_hours`, `at` w trakcie treningu |
| `module_version.metrics.comparison` | wynik bramki: zbiory, różnice, przedziały, powody |

## Konfiguracja

Django (`backend/config/settings.py`, z `.env`): `RETRAIN_AUTO` (True), `RETRAIN_THRESHOLD` (100),
`RETRAIN_HOUR` (2), stałe `RETRAIN_HOLDOUT_PCT` (20), `RETRAIN_RETRY_HOURS` (24),
`RETRAIN_FULL_EVERY` (3), opcjonalnie `RETRAIN_STALE_HOURS` (12).

Worker treningowy (zmienne środowiskowe, wartości domyślne w `retrain.Config`):

| Zmienna | Domyślnie | |
|---|---|---|
| `RETRAIN_MAMAMIA_ROOT` / `RETRAIN_MAMAMIA_MANIFEST` | `/data/mamamia`, `/data/manifests/mamamia.csv` | dane bazowe (README treningu) |
| `SEGMENTATION_MODELS_ROOT` | `/data/models` | foldery nowych wersji |
| `RETRAIN_FIRST_DATASET_ID` | 600 | ID datasetu = 600 + id wersji (≤ 999) |
| `RETRAIN_FINETUNE_EPOCHS` / `_LR` | 50 / 0.001 | fine-tune |
| `RETRAIN_FULL_EPOCHS` / `_LR` | 100 / 0.01 | trening od zera |
| `RETRAIN_OVERSAMPLE` | 3 | kopie przypadku aplikacji w treningu |
| `RETRAIN_MAX_DROP` / `RETRAIN_APP_MARGIN` / `RETRAIN_MIN_HOLDOUT` | 0.02 / 0.02 / 5 | bramka |

Wymagania na maszynie treningowej: GPU z CUDA (rezerwacja w `docker-compose.yml`), MAMA-MIA i
manifest pod `/data`, przetworzony Dataset501 (`nnUNet_preprocessed/Dataset501_DCE3/splits_final.json`)
i miejsce na dysku na dataset każdej wersji. Usługi profilu `ml`: `worker-training` (kolejka
`training`, concurrency 1) i `scheduler` (Celery beat).

## Ryzyka i dlaczego to bezpieczne

- **Zapominanie:** trening miesza dane MAMA-MIA, LR jest niski, a bramka sprawdza walidację MAMA-MIA.
- **Szum w małym holdoucie:** reguła „nie gorzej”, porównanie parami z przedziałem, holdout
  rośnie z kolejnymi wersjami; decyzję o wdrożeniu i tak podejmuje człowiek.
- **Błędy w poprawkach:** pomijane są tylko maski niezgodne z siatką obrazu. Maski bardzo różne od
  maski modelu **nie** są odfiltrowywane celowo: to zwykle przypadki, w których model chybił,
  czyli te najcenniejsze.
- **Przesunięcie rozkładu:** do poprawek trafiają głównie trudne przypadki (wybrane po
  niepewności), więc holdout jest trudniejszy niż przeciętne badanie. Kandydat i model w użyciu
  są zawsze porównywane na tych samych przypadkach, nie z liczbami sprzed miesięcy.
- **Realny zysk** pojawi się raczej przy setkach poprawek niż przy kilkudziesięciu; stąd próg
  100 i okresowy pełny trening.

## Otwarte punkty

- Niepewność segmentacji i ekstrakcji w jednej kolejce: obie w 0..1, ale mierzą co innego.
- Zatrzymanie trwającego treningu z ekranu Modele (`canStop`) nie jest zrobione: wymaga
  `revoke` zadania i sprzątania folderów.
- Metryki nie trafiają do MLflow (`mlflow_run_id` pusty); postęp i wyniki są w bazie.
- Stare datasety `Dataset6xx_DCE3AL` i ich preprocessing zostają na dysku; sprzątanie ręczne.
- Pierwszy przebieg na prawdziwym GPU nie był jeszcze wykonany. Części bez GPU są pokryte
  testami, a API nnU-Net 2.8.1 sprawdzone w obrazie workera.
