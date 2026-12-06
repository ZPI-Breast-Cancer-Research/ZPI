"""Minimal HTTP client for Orthanc (reached via ORTHANC_URL).

Orthanc may be down or not deployed at all – every call uses short timeouts and
any network/HTTP/JSON failure is raised as ``OrthancUnavailable`` (or its subclass
``OrthancUnauthorized`` when Orthanc rejects the credentials).
"""

import io
import zipfile
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

import requests
from django.conf import settings

from .errors import OrthancUnauthorized, OrthancUnavailable, StudyNotFound

# (connect, read) timeouts in seconds
TIMEOUT = (2, 5)
DOWNLOAD_TIMEOUT = (2, 60)
# Orthanc answers a study upload only after storing every instance (~250 MB: tens of seconds).
UPLOAD_TIMEOUT = (2, 300)

SERIES_INSTANCE_UID = "0020000E"


def _tag(item: dict, tag: str) -> str:
    """First value of a tag in a DICOM JSON item, e.g. ``_tag(series, "0020000E")``."""
    try:
        return item[tag]["Value"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise OrthancUnavailable(f"Orthanc response has no value for tag {tag}") from exc


class OrthancClient:
    def __init__(
        self,
        base_url: str | None = None,
        public_url: str | None = None,
        user: str | None = None,
        password: str | None = None,
    ):
        self.base_url = (base_url or settings.ORTHANC_URL).rstrip("/")
        self.public_url = (public_url or settings.ORTHANC_PUBLIC_URL).rstrip("/")
        user = settings.ORTHANC_USER if user is None else user
        password = settings.ORTHANC_PASSWORD if password is None else password
        # Basic auth only when both credentials are set.
        self.auth = (user, password) if user and password else None

    def _request(self, path: str, params: dict | None = None, timeout=TIMEOUT) -> requests.Response:
        """GET from Orthanc; failures raise OrthancUnavailable or OrthancUnauthorized."""
        try:
            response = requests.get(
                f"{self.base_url}{path}", params=params, auth=self.auth, timeout=timeout
            )
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc request {path} failed: {exc}") from exc
        if response.status_code == 401:
            raise OrthancUnauthorized(f"Orthanc rejected credentials for {path} (HTTP 401)")
        try:
            response.raise_for_status()
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc request {path} failed: {exc}") from exc
        return response

    def _get(self, path: str, params: dict | None = None):
        """GET and parse the JSON body."""
        response = self._request(path, params)
        try:
            return response.json()
        except ValueError as exc:
            raise OrthancUnavailable(f"Orthanc {path} returned invalid JSON: {exc}") from exc

    def list_series(self, study_uid: str) -> list[str]:
        """SeriesInstanceUIDs of a study (QIDO-RS)."""
        series = self._get(f"/dicom-web/studies/{study_uid}/series")
        # Orthanc answers an unknown study with 200 and an empty list, not 404.
        if not series:
            raise StudyNotFound(f"Orthanc has no study {study_uid}")
        return [_tag(item, SERIES_INSTANCE_UID) for item in series]

    def download_study(self, orthanc_id: str, dest: Path) -> Path:
        """Download one study and unpack its DICOM files into ``dest``.

        ``orthanc_id`` is Orthanc's own study id (``Study.orthanc_path``), not a
        StudyInstanceUID. Orthanc returns the study as a zip archive.
        """
        response = self._request(
            f"/studies/{quote(orthanc_id, safe='')}/archive",
            timeout=DOWNLOAD_TIMEOUT,
        )
        payload = io.BytesIO(response.content)
        if not zipfile.is_zipfile(payload):
            raise OrthancUnavailable(
                f"Orthanc /studies/{orthanc_id}/archive did not return a zip archive"
            )
        payload.seek(0)
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(payload) as archive:
            for member in archive.namelist():
                target = (dest / member).resolve()
                if not target.is_relative_to(dest.resolve()):
                    raise OrthancUnavailable(f"Orthanc archive has an unsafe path: {member}")
            archive.extractall(dest)
        return dest

    def status(self) -> str:
        """``ok``, ``unauthorized`` or ``unreachable`` based on ``GET /system``."""
        try:
            self._get("/system")
        except OrthancUnauthorized:
            return "unauthorized"
        except OrthancUnavailable:
            return "unreachable"
        return "ok"

    def list_studies(self) -> list[dict]:
        raw = self._get("/studies", params={"expand": "", "requestedTags": "ModalitiesInStudy"})
        if not isinstance(raw, list):
            raise OrthancUnavailable("Orthanc /studies returned an unexpected payload")
        return [self.map_study(study) for study in raw]

    def viewer_url(self, study_instance_uid: str | None) -> str | None:
        if not study_instance_uid:
            return None
        return f"{self.public_url}/ohif/viewer?StudyInstanceUIDs={quote(study_instance_uid)}"

    def map_study(self, study: dict) -> dict:
        tags = study.get("MainDicomTags", {})
        patient_tags = study.get("PatientMainDicomTags", {})
        requested = study.get("RequestedTags", {})
        modalities = requested.get("ModalitiesInStudy") or tags.get("ModalitiesInStudy") or ""
        uid = tags.get("StudyInstanceUID")
        return {
            "orthanc_id": study.get("ID"),
            "study_instance_uid": uid,
            "patient_id": patient_tags.get("PatientID"),
            "study_date": tags.get("StudyDate"),
            "description": tags.get("StudyDescription"),
            "modalities": [m for m in modalities.split("\\") if m],
            "series_count": len(study.get("Series", [])),
            "viewer_url": self.viewer_url(uid),
        }

    def delete_study(self, orthanc_id: str) -> None:
        """Remove a study with all its series and instances.

        A study Orthanc no longer has is fine.
        """
        self._delete(f"/studies/{orthanc_id}")

    def delete_series(self, series_instance_uid: str) -> None:
        """Remove a series (e.g. an outdated DICOM SEG) by its SeriesInstanceUID.

        A series Orthanc does not have is fine.
        """
        url = f"{self.base_url}/tools/lookup"
        try:
            response = requests.post(url, data=series_instance_uid, auth=self.auth, timeout=TIMEOUT)
            if response.status_code == 401:
                raise OrthancUnauthorized(f"Orthanc rejected credentials for {url} (HTTP 401)")
            response.raise_for_status()
            found = response.json()
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc lookup of a series failed: {exc}") from exc
        except ValueError as exc:
            raise OrthancUnavailable(f"Orthanc lookup returned invalid JSON: {exc}") from exc
        for item in found:
            if item.get("Type") == "Series":
                self._delete(f"/series/{item['ID']}")

    def _delete(self, path: str) -> None:
        url = f"{self.base_url}{path}"
        try:
            response = requests.delete(url, auth=self.auth, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc delete of {url} failed: {exc}") from exc
        if response.status_code == 401:
            raise OrthancUnauthorized(f"Orthanc rejected credentials for {url} (HTTP 401)")
        if response.status_code == 404:
            return
        try:
            response.raise_for_status()
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc delete of {url} failed: {exc}") from exc

    def upload_dicom_zip(self, archive: bytes | BinaryIO) -> dict:
        """Store a ZIP of DICOM files; a file object is streamed, not read into memory."""
        return self._post_instances(archive, "application/zip")

    def upload_dicom_file(self, path: Path) -> dict:
        """Store one DICOM file (e.g. a DICOM SEG) in Orthanc."""
        return self._post_instances(Path(path).read_bytes(), "application/dicom")

    def upload_dicom_bytes(self, data: bytes) -> dict:
        """Store one DICOM instance sent as bytes (e.g. the SEG exported by the viewer)."""
        return self._post_instances(data, "application/dicom")

    def study_instance_uid(self, orthanc_id: str) -> str:
        """The StudyInstanceUID of a study stored in Orthanc under ``orthanc_id``."""
        study = self._get(f"/studies/{orthanc_id}")
        try:
            return study["MainDicomTags"]["StudyInstanceUID"]
        except (KeyError, TypeError) as exc:
            raise OrthancUnavailable(f"Orthanc study {orthanc_id} has no StudyInstanceUID") from exc

    def _post_instances(self, data: bytes | BinaryIO, content_type: str):
        url = f"{self.base_url}/instances"
        try:
            response = requests.post(
                url,
                data=data,
                auth=self.auth,
                headers={"Content-Type": content_type},
                timeout=UPLOAD_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise OrthancUnavailable(f"Orthanc upload to {url} failed: {exc}") from exc

        if response.status_code == 401:
            raise OrthancUnauthorized("Orthanc rejected credentials during upload (HTTP 401)")

        try:
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise OrthancUnavailable(f"Orthanc upload response invalid: {exc}") from exc
