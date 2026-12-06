# 0005. Rejestr wersji modelu segmentacji: wagi w MinIO, wersja w bazie

Data: 2026-12-03
Status: Zaakceptowana

## Kontekst

Worker segmentacji ładuje jeden folder z wagami nnU-Net, wskazany zmienną `SEGMENTATION_MODEL_DIR` (`_model()` w `workers/segmentation/tasks.py`). Folder jest kopiowany na maszynę ręcznie, więc nowa wersja to podmiana plików i restart workera.

Ekran Modele ma już cykl życia wersji: `ModelVersion` ze statusami, `put_in_use` z okresami użycia (`ModuleUsagePeriod`), promocję, odrzucenie i przywrócenie wersji z archiwum (`rollback_model` w `backend/mlops/views.py`), z wpisami w dzienniku. Żaden z tych kroków nie zmienia jednak modelu, którym worker liczy badania: `ModelVersion` nie wskazuje na wagi, a worker nie pyta bazy, którą wersję załadować. Wynik segmentacji zapisuje wersję (`_model_version` dopasowuje `model.json` do `ModelVersion.version`), ale tylko wtedy, gdy ktoś ręcznie założył wiersz o tej samej nazwie.

Fakty techniczne:
- README (4.3, 4.4) i `docs/ARCHITECTURE.md` (diagram treningu, „Rejestr modeli”) opisują rejestr MLflow z aliasami `@challenger` i `@champion` oraz wagami w `s3://mlflow`. W kodzie tego nie ma: kontener `mlflow` działa, `backend/mlops/mlflow_client.py` sprawdza tylko jego stan na stronie statusu, a pole `ModelVersion.mlflow_run_id` nie jest nigdzie zapisywane;
- bucket `models` istnieje (`BUCKET_MODELS` w `backend/common/storage.py`, z `upload_file` i `download_file`); segmentacja go nie używa;
- `model.json` przy modelu był pisany ręcznie (przy Dataset502 z literówką `"vesrion"`). Od #152 generuje go i sprawdza `workers/training/segmentation/model_spec.py`: kolejność kanałów zgodna z `workers/segmentation/channels.py`, etykieta guza, checkpointy `.safetensors`, trener znajdowany przez nnU-Net;
- model bazowy to Dataset502: nnU-Net 2.9 (commit przypięty w #152), checkpointy safetensors, trener `nnUNetTrainer_PGPS_500epochs` przez `nnUNet_extTrainer`;
- #150 wprowadził folder wag na dysku maszyny z GPU (`ModelVersion.weights_path`, checkpointy `.pth`, Dataset501). Zmiana została cofnięta w #151, powody są w opisie tego PR.

Drivery:
- **Q4**: nowa wersja trafia do użycia tylko decyzją człowieka, przełączenie bez restartu, badanie rozpoczęte na wersji N kończy się na wersji N, rollback ≤ 5 min z interfejsu;
- **Q2**: model niezgodny z preprocessingiem nie zostaje uruchomiony;
- **Q5**: dla każdego wyniku wiadomo, którą wersją powstał;
- **Q3**: przerwane wgrywanie nie zostawia wersji, którą worker uzna za gotową;
- **Q1**: wagi i rejestr zostają w infrastrukturze szpitala;
- **P2 krok 6 i 6a**, „Rejestr modeli i przełączanie wersji”: inferencja ładuje aktualny model produkcyjny z rejestru.

## Rozważane opcje

- **A. Wagi w MinIO pod `models/seg/<wersja>/`, wersja w bazie (`ModelVersion.weights_uri`), MLflow poza ścieżką aplikacji**
  - \+ Jedno źródło prawdy o wersji w użyciu: baza, która już ma promocję, rollback, okresy użycia i dziennik (Q4, Q5).
  - \+ MinIO już jest w każdym wdrożeniu i działa tak samo na każdej maszynie.
  - \+ Opublikowana wersja się nie zmienia, a manifest z sumami SHA-256 pozwala wykryć wersję niepełną lub uszkodzoną (Q3).
  - \- Worker pobiera wagi i trzyma je w lokalnym cache; pierwsze badanie po promocji czeka na pobranie.
- **B. Jak A, a MLflow dalej do śledzenia przebiegów treningu** (parametry, krzywe, metryki), bez rejestru
  - \+ Wygodny podgląd eksperymentów.
  - \- Drugi system do utrzymania; metryki potrzebne w aplikacji (porównanie na ekranie Modele) i tak trafiają do bazy.
- **C. Rejestr MLflow z aliasami, jak w README**
  - \+ Standardowe narzędzie, artefakty i wersje w jednym miejscu.
  - \- Dubluje cykl życia wersji, który jest już w bazie; aliasy trzeba synchronizować ze statusami i dziennikiem, a rozjazd oznacza model w użyciu inny niż na ekranie.
  - \- Worker zależy od jeszcze jednej usługi przy każdym badaniu.
- **D. Folder na dysku maszyny z GPU (`weights_path`), jak w #150**
  - \+ Najprostsze.
  - \- Działa tylko na jednej maszynie; brak niezmienności i sprawdzenia, czy wersja jest kompletna; usunięcie folderu psuje rollback.

## Decyzja

Wybieramy **opcję A**. Wersję publikuje jedno polecenie (`publish`): sprawdza folder wyniku treningu (`model_spec`), wgrywa do `models/seg/<wersja>/` tylko pliki potrzebne do inferencji (`model.json`, `plans.json`, `dataset.json`, `fold_<f>/checkpoint_final.safetensors`), **na końcu** `weights_manifest.json` z sumą SHA-256 i rozmiarem każdego pliku, a potem tworzy `ModelVersion` w statusie `NEW` z `weights_uri` wskazującym ten prefiks. Magazyn obiektów nie zapisuje folderu atomowo, więc wersja bez manifestu nie istnieje. Publikacja odmawia, gdy wersja o tej nazwie jest już w bazie albo pod jej prefiksem w MinIO. Opublikowany prefiks nigdy się nie zmienia; nowa wersja to nowy prefiks.

Worker na początku każdego zadania odczytuje wersję `PRODUCTION`, a jeśli nie ma jej w lokalnym cache, pobiera ją i sprawdza sumy z manifestu. Ta wersja liczy całe badanie i zostaje zapisana w wyniku. Promocja i rollback na ekranie Modele działają od następnego badania, bez restartu. Dopóki żadna wersja nie jest opublikowana, worker używa `SEGMENTATION_MODEL_DIR` i zapisuje ostrzeżenie w logu; ta ścieżka znika po publikacji Dataset502.

Dotrenowanie na poprawkach (P2 kroki 1–3: dane, holdout, bramka, start treningu) nie jest częścią tej decyzji; dostanie osobny ADR, który oprze się na tym rejestrze.

Kryteria akceptacji (testy):
- folder bez `checkpoint_final.safetensors` → błąd z nazwą brakującego pliku, w MinIO i w bazie nic nie powstaje;
- poprawny folder → pod `models/seg/<wersja>/` są tylko pliki inferencji i manifest, a `weights_uri` wskazuje ten prefiks;
- wersja o istniejącej nazwie → odmowa, nic nie zostaje nadpisane;
- wgrywanie przerwane przed manifestem → worker nie uznaje wersji za gotową;
- plik pobrany z inną sumą niż w manifeście → worker odmawia załadowania wersji i zadanie kończy się błędem z powodem;
- rollback na ekranie Modele → kolejne badanie liczy przywrócona wersja.

## Konsekwencje

- \+ Promocja i rollback z ekranu Modele zmieniają model, którym liczone są badania, bez restartu (Q4); każdy wynik wskazuje swoją wersję (Q5).
- \+ Zespół dostarcza nowy model jednym poleceniem (P2, ścieżka 1a), zanim powstanie dotrenowanie.
- \+ Ta sama walidacja (`model_spec`) przy każdej publikacji: model z inną kolejnością faz albo bez safetensors nie trafi do rejestru (Q2).
- \- Worker potrzebuje miejsca na cache wag (setki MB na wersję) i sprzątania starych wersji.
- \- README (4.3, 4.4) i `docs/ARCHITECTURE.md` opisują rejestr MLflow, którego nie ma; trzeba je poprawić w tym samym PR co kod.
- \- **Do decyzji zespołu:** opcja B (MLflow zostaje tylko do eksperymentów) czy usunięcie kontenera `mlflow` i pola `mlflow_run_id` osobnym PR. Rekomendacja: usunąć, bo nic z niego nie korzysta, a `worker-segmentation` i `worker-training` czekają na niego przy starcie (`depends_on`).
- Do zrobienia: migracja `ModelVersion.weights_uri`; `publish` (walidacja, wgrywanie, manifest, wiersz w bazie, CLI); worker ładujący wersję produkcyjną z MinIO z cache i sprawdzeniem sum; publikacja Dataset502; w `ARCHITECTURE.md` strzałki worker-segmentation ↔ MinIO (wagi) i „Rejestr modeli” jako baza + MinIO; w `architecture-drivers.md` odwołanie do tego ADR przy P2.
