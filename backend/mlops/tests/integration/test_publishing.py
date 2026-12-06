"""Registering a published segmentation version (ADR 0005): a NEW row with weights_uri and an
audit entry, or a refusal for a taken name."""

import pytest
from audit.models import AuditKind, AuditLog
from mlops.models import ModelVersion
from mlops.publishing import VersionTaken, check_version_free, register_version

URI = "s3://models/seg/502-v1/"


def _register(**overrides):
    row = {"version": "502-v1", "name": "Dataset502_DCE3", "weights_uri": URI}
    row.update(overrides)
    return register_version(published_by="jlizak", **row)


@pytest.mark.django_db
def test_a_free_name_passes_the_check():
    check_version_free("502-v1")


@pytest.mark.django_db
def test_a_taken_name_is_refused_before_the_upload():
    # Arrange
    ModelVersion.objects.create(
        module="seg", name="old", version="502-v1", status=ModelVersion.StatusChoices.ARCHIVED
    )

    # Act / Assert
    with pytest.raises(VersionTaken, match="archived"):
        check_version_free("502-v1")


@pytest.mark.django_db
def test_the_same_name_in_another_module_is_free():
    # Arrange
    ModelVersion.objects.create(module="ocr", name="ocr", version="502-v1")

    # Act / Assert
    check_version_free("502-v1")


@pytest.mark.django_db
def test_register_creates_a_new_version_pointing_at_the_prefix():
    # Act
    model = _register()

    # Assert
    model.refresh_from_db()
    assert (model.module, model.version, model.name) == ("seg", "502-v1", "Dataset502_DCE3")
    assert model.status == ModelVersion.StatusChoices.NEW
    assert model.weights_uri == URI


@pytest.mark.django_db
def test_register_writes_model_published_with_who_published():
    # Act
    _register()

    # Assert
    entry = AuditLog.objects.get()
    assert entry.kind == AuditKind.MODEL_PUBLISHED
    assert entry.object == "seg v502-v1"
    assert entry.detail == URI
    assert entry.fallback_login == "jlizak"
    assert entry.user is None


@pytest.mark.django_db
def test_register_of_a_taken_name_changes_nothing():
    # Arrange
    old = ModelVersion.objects.create(
        module="seg", name="old", version="502-v1", weights_uri="s3://models/seg/old/"
    )

    # Act
    with pytest.raises(VersionTaken):
        _register()

    # Assert
    old.refresh_from_db()
    assert old.weights_uri == "s3://models/seg/old/"
    assert ModelVersion.objects.filter(module="seg").count() == 1
    assert not AuditLog.objects.exists()
