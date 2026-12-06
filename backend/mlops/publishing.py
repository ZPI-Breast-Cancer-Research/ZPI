"""The database half of publishing a segmentation version (ADR 0005): the ModelVersion row.

The files go to MinIO first (workers/training/publishing.py); the row is created only after
weights_manifest.json is there, so a row with weights_uri always points at a complete version.
No imports from workers: the backend container and CI do not have that package.
"""

from audit.models import AuditKind
from audit.utils import record_audit
from django.db import IntegrityError, transaction

from mlops.models import ModelVersion

SEG = ModelVersion.ModuleChoices.SEG


class VersionTaken(Exception):
    """A segmentation version of this name is already in the database."""


def check_version_free(version: str) -> None:
    """Raise VersionTaken before anything is uploaded, so a taken name costs no upload."""
    existing = ModelVersion.objects.filter(module=SEG, version=version).first()
    if existing is not None:
        raise VersionTaken(f"Segmentation version {version} already exists ({existing.status})")


def register_version(
    *, version: str, name: str, weights_uri: str, published_by: str
) -> ModelVersion:
    """Create the NEW ModelVersion of a published version and its audit entry, together.

    published_by: who ran the command (a login, no request in a CLI): AuditLog.fallback_login.
    Called only after the manifest is uploaded. Raises VersionTaken if the name was taken in
    the meantime (the unique constraint module+version, not a second check).
    """
    try:
        with transaction.atomic():
            model = ModelVersion.objects.create(
                module=SEG,
                version=version,
                name=name,
                weights_uri=weights_uri,
                status=ModelVersion.StatusChoices.NEW,
            )
            record_audit(
                None,
                AuditKind.MODEL_PUBLISHED,
                f"seg v{version}",
                weights_uri,
                fallback_login=published_by,
            )
    except IntegrityError as error:
        raise VersionTaken(f"Segmentation version {version} already exists") from error
    return model
