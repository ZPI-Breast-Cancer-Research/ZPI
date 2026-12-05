# 0008. Fine-tuning: wagi wersji bazowej, jej plany, osobny proces nnU-Net, wynik jako nowa wersja

Data: 2026-12-05
Status: Proponowana

## Kontekst

ADR 0006 opisuje przebieg dotrenowania, ADR 0007 jego dane: po eksporcie jest zbiór `Dataset6xx_AL` w `nnUNet_raw` i jego `splits_final.json` (fold 0: szpital + domieszka MAMA-MIA w treningu, walidacja foldu 0 modelu bazowego w walidacji). Brakuje samego treningu i tego, co z niego wychodzi. P2 kroki 2–4: trening na poprawkach, ocena, propozycja nowej wersji; decyzję o produkcji podejmuje człowiek.

Fakty z kodu:
- wersja w rejestrze (ADR 0005) to katalog trenera nnU-Net w MinIO: `model.json`, `plans.json`, `dataset.json`, `fold_<n>/checkpoint_final.safetensors`; bez `dataset_fingerprint.json`; worker pobiera go `fetch_version` do cache;
- `TrainingRun.base_version` to wersja `PRODUCTION` w chwili startu, `TrainingRun.version` to nazwa wersji, którą przebieg opublikuje (ADR 0006);
- nnU-Net 2.9: `load_pretrained_weights` (opcja `-pretrained_weights`) **nie przenosi warstw segmentacyjnych** (`.seg_layers.`), sprawdza zgodność kształtów pozostałych; trener na starcie kopiuje `dataset_fingerprint.json` z `nnUNet_preprocessed`, więc bez niego trening się nie zaczyna; inferencja buduje sieć statyczną metodą klasy trenera zapisanej w checkpoincie (`trainer_name`), bez wywołania jego `__init__`; klasy spoza nnU-Net znajduje przez `nnUNet_extTrainer`;
- augmentacja nnU-Net działa w procesach potomnych; proces roboczy Celery (prefork) jest procesem demonicznym i nie może mieć dzieci;
- jedna karta RTX 2070 (8 GB); worker segmentacji trzyma model w pamięci GPU (`SEGMENTATION_PRELOAD`); trening 3d_fullres potrzebuje kilku GB;
- #150 (cofnięty w #151): fine-tuning w procesie Celery, klasa trenera przemianowana na `nnUNetTrainer`, przeniesienie planów `nnUNetv2_move_plans_between_datasets` z katalogu `nnUNet_preprocessed` modelu bazowego.

## Rozważane opcje

Punkt startu:
- **A. Wagi wersji bazowej z rejestru, wszystkie warstwy, plany tej wersji**: `plans.json` pobranej wersji jako plany nowego zbioru, pełny `state_dict` z jej checkpointu
  - \+ Ta sama sieć i normalizacja co model w użyciu; nie zależy od lokalnego `nnUNet_preprocessed` modelu bazowego (którego na serwerze szpitala nie ma).
  - \+ Warstwa segmentacyjna nie startuje od zera, więc krótki trening nie traci tego, co model umiał.
  - \- Własny kod ładowania wag (kilka linii, ta sama funkcja nnU-Net `load_network_weights`).
- **B. `-pretrained_weights` nnU-Net**
  - \+ Bez własnego kodu.
  - \- Losowe warstwy segmentacyjne na starcie: pierwsze epoki psują wyjście, krótki fine-tuning musi je odbudować.
- **C. Trening od zera na szpitalu + MAMA-MIA**
  - \- Setki epok (dni na RTX 2070) przy każdym przebiegu.

Gdzie działa trening:
- **D. Osobny proces (`python -m workers.training.segmentation.finetune`) uruchamiany przez zadanie Celery**: zadanie co kilkadziesiąt sekund czyta postęp z pliku, wysyła heartbeat, a po zatrzymaniu przebiegu kończy proces
  - \+ Augmentacja nnU-Net działa (proces nie jest demoniczny); stop z ekranu zatrzymuje też GPU; błąd CUDA nie zabija workera.
- **E. W procesie Celery** (jak #150)
  - \- Proces demoniczny nie uruchomi procesów augmentacji; zatrzymanie przerywa zadanie, ale nie zwalnia pamięci GPU.

## Decyzja

Wybieramy **A** i **D**.

1. **Baza**: `TrainingRun.base_version`; bez niej przebieg kończy się `failed` („brak wersji bazowej”). Wersja jest pobierana przez `fetch_version` (te same sumy SHA-256 co w workerze segmentacji). Bierzemy jej fold 0.
2. **Przygotowanie zbioru** (po eksporcie z ADR 0007):
   - `plans.json` wersji bazowej → `nnUNet_preprocessed/Dataset6xx_AL/nnUNetPlans.json` ze zmienioną nazwą zbioru;
   - `nnUNetv2_extract_fingerprint` (trener go wymaga; dla MRI z normalizacją z-score nie zmienia preprocessingu);
   - `dataset.json` zbioru z `nnUNet_raw` obok planów (normalnie kopiuje go krok planowania nnU-Net, a `nnUNetv2_preprocess` czyta go z `nnUNet_preprocessed`);
   - `nnUNetv2_preprocess` z tymi planami, tylko `3d_fullres`.
3. **Trener `nnUNetTrainer_FineTune`** (`workers/segmentation/trainers/`, obok `nnUNetTrainer_PGPS_500epochs`, więc worker segmentacji go znajdzie):
   - sieć z planów jak w `nnUNetTrainer` (ta sama architektura co baza, także dla bazy PGPS: PGPS zmienia tylko rozmiar łatki w treningu);
   - przed treningiem ładuje **pełny** `state_dict` bazy (ścisła zgodność kluczy i kształtów, inaczej błąd);
   - `RETRAIN_EPOCHS` epok (domyślnie 50), `RETRAIN_INITIAL_LR` (domyślnie 1e-3, dziesięć razy mniej niż trening od zera), reszta bez zmian;
   - po każdej epoce zapisuje postęp (epoka, liczba epok) do pliku wskazanego przez środowisko.
   - Nazwa trenera trafia do checkpointu, więc `model.json` i rejestr mówią prawdę o tym, jak powstały wagi.
4. **Proces treningu**: `python -m workers.training.segmentation.finetune` w osobnym procesie. Najpierw sprawdza wolną pamięć GPU (`RETRAIN_MIN_GPU_MB`, domyślnie 6000); za mało → kończy się z czytelnym powodem („GPU zajęte, zatrzymaj worker segmentacji albo poczekaj”), zamiast paść w połowie z OOM. Zadanie Celery:
   - co `30 s` czyta plik postępu → `progress(run_id, epoch, epochs)` (heartbeat i ETA na ekranie Modele);
   - `RunEnded` (stop z ekranu) → `terminate`, po 30 s `kill`; przebieg zostaje `cancelled`;
   - kod wyjścia ≠ 0 → `failed` z końcówką wyjścia procesu.
5. **Wynik**: katalog trenera z `nnUNet_results` → `model.json` (`model_spec`, `version` = `TrainingRun.version`, fold 0, opcje inferencji takie jak w wersji bazowej, w `source` wersja bazowa i id przebiegu) → publikacja jak w ADR 0005 (`publishing.publish`, autor: login zlecającego albo `system`) → wersja `NEW` → `finish(run_id, wersja)` (`succeeded`). Po zakończeniu przebiegu pliki znikają z dysku (ADR 0007 pkt 5), także `nnUNet_results/Dataset6xx_AL`; wagi zostają w MinIO.
6. **Nowa wersja nie zastępuje modelu w użyciu.** Ma status `NEW`; ocenę na zbiorach testowych i odrzucenie wersji gorszej od bazy opisuje ADR 0009 (bramka jakości). Do tego czasu wersję proponuje człowiek z ekranu Modele, jak każdą opublikowaną.

Poza tą decyzją: bramka jakości (ocena kandydata i bazy na szpitalnym zbiorze testowym i 130 przypadkach testowych MAMA-MIA, reguła „nie gorszy”), nocne okno, współdzielenie GPU z workerem segmentacji inaczej niż przez odmowę.

Kryteria akceptacji (testy):
- plany wersji bazowej trafiają do nowego zbioru ze zmienioną nazwą, reszta bez zmian;
- trener ładuje wszystkie warstwy bazy, także segmentacyjne; niezgodna sieć → błąd przed treningiem;
- postęp z pliku → `epoch`/`epochs`/heartbeat przebiegu; stop z ekranu → proces zakończony, przebieg `cancelled`;
- za mało wolnej pamięci GPU → przebieg `failed` z powodem, bez treningu;
- proces kończy się błędem → `failed` z końcówką jego wyjścia;
- udany trening → wersja `NEW` w rejestrze z `weights_uri`, przebieg `succeeded` z `result_version`, model w produkcji bez zmian;
- brak wersji bazowej → `failed` przed eksportem.

## Konsekwencje

- `worker-training` potrzebuje GPU (rezerwacja w compose) i kodu `workers/segmentation` w obrazie (konwersja, trenery). Na jednej karcie trening wymaga zatrzymania albo braku modelu w pamięci workera segmentacji; segmentacja w czasie treningu może zabraknąć pamięci.
- Przebieg trwa godziny; ETA na ekranie liczy się z tempa epok. Zmierzone na RTX 2070 (przebiegi 1–3, 2026-12-05): epoka ok. 155 s, walidacja nnU-Net po treningu ok. 37 s na przypadek (z odbiciami lustrzanymi), preprocessing ok. 100 przypadków kilka minut; 50 epok i 50 przypadków walidacji to ok. 3 h. Na test przepływu: mniej epok, `RETRAIN_MAMAMIA_MIN` i `RETRAIN_BASE_VALIDATION`.
- Proces treningu ustawia domyślnie `nnUNet_compile=false`: `torch.compile` potrzebuje kompilatora C, którego obraz `worker-training` nie ma, a przy 50 epokach zysk jest niewielki. `nnUNet_compile=true` w środowisku włącza go z powrotem (obraz potrzebuje wtedy `build-essential`).
- `nnUNet_results` dostaje na czas przebiegu katalog `Dataset6xx_AL`; publikacja kopiuje wagi do MinIO.
- Trener fine-tuningu musi zostać w repozytorium tak długo, jak istnieją wersje nim wytrenowane.
