import re

from common.storage import is_avaible
from django.conf import settings
from django.db import DatabaseError, connection
from django.utils import timezone
from mlops.mlflow_client import MlflowClient
from patients.orthanc_client import OrthancClient
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from users.permissions import require_permission


def _database_ok() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return False
    return True


# Orthanc client status -> state of the "orthanc" component on the status page
ORTHANC_STATES = {"ok": "ok", "unauthorized": "unknown", "unreachable": "down"}


def _component(key, state, detail=None) -> dict:
    return {"key": key, "state": state, "since": None, "detail": detail}


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    """200 while the API and DB are up (the rest is reported only); 503 if the DB is down.

    The top-level keys are what the PACS indicator and the container healthcheck read;
    "components" feeds the status page. A component nothing checks yet is "unknown", not "ok".
    """
    db_ok = _database_ok()
    orthanc = OrthancClient().status()
    mlflow = MlflowClient().status()
    # the workers need the database; while it is up nothing here checks them yet
    worker_state = "unknown" if db_ok else "down"

    body = {
        "status": "ok" if db_ok else "error",
        "database": "ok" if db_ok else "error",
        "orthanc": orthanc,
        "mlflow": mlflow,
        "storage": "ok" if is_avaible() else "error",
        "checkedAt": timezone.now().isoformat(),
        "components": [
            _component(
                "orthanc",
                ORTHANC_STATES.get(orthanc, "unknown"),
                "401" if orthanc == "unauthorized" else None,
            ),
            _component("pacs", "unknown"),
            _component("segmentation", worker_state),
            _component("extraction", worker_state),
            _component("training", worker_state),
            _component("llm", "unknown"),
            _component("registry", "ok" if mlflow == "ok" else "down", "MLflow"),
        ],
        "profile": getattr(settings, "SYSTEM_PROFILE", "gpu1"),
        "retraining": getattr(settings, "RETRAIN_ENABLED", True),
    }
    return Response(
        body, status=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    )


# What the gateway lets through to Orthanc: reading studies in the viewer (QIDO, WADO, frames)
# and the OHIF app. Not STOW (a write), not /dicom-web/servers (sending studies to another PACS).
READ_METHODS = ("GET", "HEAD")
_READABLE = re.compile(r"^/(dicom-web/(studies|series|instances)(/|$)|ohif/)")


def _readable(uri: str) -> bool:
    path = uri.split("?", 1)[0]
    # nginx matches the decoded, normalised path; anything that would read differently is refused
    return bool(_READABLE.match(path)) and ".." not in path and "%" not in path


@api_view(["GET"])
@require_permission(["review"])
def orthanc_auth(request):
    """nginx auth_request for /dicom-web/ and /ohif/: 204 lets the request through to Orthanc.

    The gateway sends the original method and URI; read-only requests of a reviewer pass. The
    gateway's own rules (infra/gateway) refuse the same, this is the second layer.
    """
    method = request.headers.get("X-Original-Method", "")
    uri = request.headers.get("X-Original-URI", "")
    if method not in READ_METHODS or not _readable(uri):
        return Response({"detail": "Tylko odczyt badań."}, status=status.HTTP_403_FORBIDDEN)
    return Response(status=status.HTTP_204_NO_CONTENT)
