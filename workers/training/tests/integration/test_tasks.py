"""training.run with the database (ADR 0006), the export and the fine-tuning replaced by fakes
(they have their own tests in test_exporting.py and test_finetuning.py)."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.django_db


def _run(status="queued"):
    from mlops.models import TrainingRun

    return TrainingRun.objects.create(version="502-v1-r1", status=status)


@pytest.fixture
def worker(monkeypatch, tmp_path):
    """training.run with its directories in tmp_path, export_run replaced by `fake.export` and
    fine_tune by `fake.fine_tune`.

    The fakes leave files where the real steps do, so the clean-up can be checked; the fake
    fine-tuning ends the run with a NEW version, like the real one.
    """
    from mlops import training_runs
    from mlops.models import ModelVersion

    from workers.training import exporting, finetuning, tasks
    from workers.training.segmentation.export import RunDataset

    monkeypatch.setenv("nnUNet_raw", str(tmp_path / "raw"))
    monkeypatch.setenv("nnUNet_preprocessed", str(tmp_path / "preprocessed"))
    monkeypatch.setenv("nnUNet_results", str(tmp_path / "results"))
    monkeypatch.setenv(tasks.WORK_ROOT_ENV, str(tmp_path / "training"))
    # settings read the developer's .env into the environment; the default must not depend on it
    monkeypatch.delenv(tasks.KEEP_FILES_ENV, raising=False)

    class Fake:
        def __init__(self):
            self.calls = []
            self.error = None  # raised after the files are written
            self.during = None  # called with the run id, as if it happened during the export

        def export(self, run_id, work_dir, nnunet_raw, nnunet_preprocessed):
            self.calls.append((run_id, work_dir, nnunet_raw, nnunet_preprocessed))
            if self.during is not None:
                self.during(run_id)
            name = f"Dataset{600 + run_id % 300}_AL"
            for directory in (work_dir, nnunet_raw / name, nnunet_preprocessed / name):
                directory.mkdir(parents=True)
                (directory / "file").touch()
            if self.error is not None:
                raise self.error
            dataset = RunDataset(600 + run_id, nnunet_raw / name, Path("s"), 12, 3, 50, 50)
            return exporting.ExportSummary(dataset, {7: "affine differs"})

        def fine_tune(self, run_id, dataset, work_dir, nnunet_preprocessed, nnunet_results):
            self.tuned.append((run_id, dataset.dataset_id, work_dir, nnunet_results))
            trained = nnunet_results / dataset.dataset_dir.name / "trainer" / "fold_0"
            trained.mkdir(parents=True)
            if self.tune_error is not None:
                raise self.tune_error
            run = training_runs.TrainingRun.objects.get(pk=run_id)
            version = ModelVersion.objects.create(module="seg", version=run.version, status="new")
            training_runs.finish(run_id, version)
            return version

    fake = Fake()
    fake.tuned = []
    fake.tune_error = None
    monkeypatch.setattr(exporting, "export_run", fake.export)
    monkeypatch.setattr(finetuning, "fine_tune", fake.fine_tune)
    monkeypatch.setattr(finetuning, "check_base", lambda run_id: None)
    return tasks, fake, tmp_path


def test_a_run_exports_fine_tunes_and_succeeds_with_the_new_version(worker):
    tasks, fake, tmp_path = worker
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    work_dir = tmp_path / "training" / f"run-{run.pk}"
    assert fake.calls == [(run.pk, work_dir, tmp_path / "raw", tmp_path / "preprocessed")]
    assert fake.tuned == [(run.pk, 600 + run.pk, work_dir, tmp_path / "results")]
    assert run.status == "succeeded"
    assert run.result_version.version == "502-v1-r1"
    assert run.error == ""
    assert run.started_at and run.finished_at


def test_without_a_base_version_the_run_fails_before_the_export(worker, monkeypatch):
    from workers.training import finetuning
    from workers.training.segmentation.finetune import FineTuneError

    tasks, fake, _ = worker

    def no_base(run_id):
        raise FineTuneError("brak wersji bazowej w rejestrze")

    monkeypatch.setattr(finetuning, "check_base", no_base)
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert run.error == "Dotrenowanie: brak wersji bazowej w rejestrze"
    assert fake.calls == []


def test_a_failed_fine_tuning_fails_the_run_with_the_reason(worker):
    from workers.training.segmentation.finetune import FineTuneError

    tasks, fake, _ = worker
    fake.tune_error = FineTuneError("GPU zajęte: wolne 1500 MB, potrzeba 6000 MB")
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert run.error == "Dotrenowanie: GPU zajęte: wolne 1500 MB, potrzeba 6000 MB"
    assert run.result_version is None


def test_a_failed_evaluation_fails_the_run_as_an_evaluation_error(worker):
    from workers.training.segmentation.finetune import GateError

    tasks, fake, _ = worker
    fake.tune_error = GateError("ocena candidate na Dataset599_GATE failed (1): no cases")
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert run.error.startswith("Ocena: ocena candidate na Dataset599_GATE failed")


@pytest.mark.parametrize("error", [None, "export", "fine-tuning"])
def test_the_run_files_are_removed_whatever_the_outcome(worker, error):
    from workers.training.segmentation.export import ExportError
    from workers.training.segmentation.finetune import FineTuneError

    tasks, fake, tmp_path = worker
    fake.error = ExportError("no hospital training case left") if error == "export" else None
    fake.tune_error = FineTuneError("training failed") if error == "fine-tuning" else None
    run = _run()

    tasks.run(run.pk)

    for directory in ("training", "raw", "preprocessed", "results"):
        path = tmp_path / directory
        assert not path.exists() or not list(path.iterdir()), directory


def test_with_keep_files_the_run_files_stay_for_inspection(worker, monkeypatch, caplog):
    tasks, _, tmp_path = worker
    monkeypatch.setenv(tasks.KEEP_FILES_ENV, "1")
    run = _run()

    tasks.run(run.pk)

    assert (tmp_path / "training" / f"run-{run.pk}" / "file").exists()
    assert len(list((tmp_path / "raw").iterdir())) == 1
    assert len(list((tmp_path / "preprocessed").iterdir())) == 1
    assert len(list((tmp_path / "results").iterdir())) == 1
    assert "files kept" in caplog.text


def test_an_export_error_fails_the_run_with_the_reason(worker):
    from workers.training.segmentation.export import ExportError

    tasks, fake, _ = worker
    fake.error = ExportError("no hospital training case left to export")
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert run.error == "Eksport danych: no hospital training case left to export"


def test_orthanc_down_during_the_export_fails_the_run(worker):
    from patients.errors import OrthancUnavailable

    tasks, fake, _ = worker
    fake.error = OrthancUnavailable("Orthanc request failed: connection refused")
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert "connection refused" in run.error


def test_a_run_stopped_during_the_export_stays_cancelled(worker):
    from mlops.models import TrainingRun
    from mlops.training_runs import RunEnded

    tasks, fake, tmp_path = worker
    run = _run()
    fake.during = lambda run_id: TrainingRun.objects.filter(pk=run_id).update(status="cancelled")
    fake.error = RunEnded(f"Training run {run.pk} is not active any more")

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "cancelled"
    assert run.error == ""
    assert not list((tmp_path / "training").iterdir())


def test_without_the_nnunet_directories_the_run_fails_before_the_export(worker, monkeypatch):
    tasks, fake, _ = worker
    monkeypatch.delenv("nnUNet_preprocessed")
    run = _run()

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "failed"
    assert "nnUNet_preprocessed" in run.error
    assert fake.calls == []


def test_a_run_cancelled_in_the_queue_is_not_started(worker):
    tasks, fake, _ = worker
    run = _run(status="cancelled")

    tasks.run(run.pk)

    run.refresh_from_db()
    assert run.status == "cancelled"
    assert run.started_at is None
    assert fake.calls == []
