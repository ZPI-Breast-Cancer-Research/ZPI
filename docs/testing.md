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
pytest workers/segmentation workers/training   # wymagają highdicom, SimpleITK, dicom2nifti
cd frontend && npm test                  # albo npm run test:unit / test:integration
```

Przydatne: `-k <fragment nazwy>`, `-x` (stop na pierwszym błędzie), `--lf` (tylko ostatnio
nieudane), `--collect-only -q` (policz testy bez uruchamiania).

Na Windowsie 4 testy `workers/training/tests/unit/test_build_nnunet_dataset.py` wymagają
uprawnień do tworzenia symlinków (tryb dewelopera); na Linuxie przechodzą.
