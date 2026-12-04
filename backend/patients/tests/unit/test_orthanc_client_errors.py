"""Orthanc down, refusing the credentials or answering nonsense always ends in a named error.

The study list, the import, the worker and the health check rely on that: they catch
OrthancUnavailable (and its subclass OrthancUnauthorized), never a raw requests exception.
"""

from unittest import mock

import pytest
import requests
from patients.orthanc_client import OrthancClient, OrthancUnauthorized, OrthancUnavailable

BASE = "http://orthanc.test:8042"


def _client(user="", password=""):
    return OrthancClient(
        base_url=BASE, public_url="http://public.test", user=user, password=password
    )


def _response(payload=None, status_code=200, invalid_json=False):
    response = mock.Mock(status_code=status_code)
    if invalid_json:
        response.json.side_effect = ValueError("Expecting value")
    else:
        response.json.return_value = payload
    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(f"{status_code} error")
    return response


@pytest.fixture
def get():
    with mock.patch("patients.orthanc_client.requests.get") as patched:
        yield patched


@pytest.fixture
def post():
    with mock.patch("patients.orthanc_client.requests.post") as patched:
        yield patched


@pytest.fixture
def delete():
    with mock.patch("patients.orthanc_client.requests.delete") as patched:
        yield patched


# --- reading ---


@pytest.mark.parametrize(
    "failure",
    [requests.ConnectionError("refused"), requests.Timeout("read timed out")],
    ids=["no-connection", "timeout"],
)
def test_a_read_without_an_answer_is_unavailable(get, failure):
    get.side_effect = failure

    with pytest.raises(OrthancUnavailable, match="/studies"):
        _client().list_studies()


def test_a_read_with_rejected_credentials_is_unauthorized(get):
    get.return_value = _response(status_code=401)

    with pytest.raises(OrthancUnauthorized):
        _client().list_studies()


def test_a_read_with_a_server_error_is_unavailable_not_unauthorized(get):
    get.return_value = _response(status_code=500)

    with pytest.raises(OrthancUnavailable) as raised:
        _client().list_studies()
    assert not isinstance(raised.value, OrthancUnauthorized)


def test_an_answer_that_is_not_json_is_unavailable(get):
    get.return_value = _response(invalid_json=True)

    with pytest.raises(OrthancUnavailable, match="invalid JSON"):
        _client().list_studies()


def test_a_study_list_that_is_not_a_list_is_unavailable(get):
    get.return_value = _response({"error": "unexpected"})

    with pytest.raises(OrthancUnavailable, match="unexpected payload"):
        _client().list_studies()


def test_a_series_without_its_uid_is_unavailable(get):
    get.return_value = _response([{"00080060": {"Value": ["MR"]}}])

    with pytest.raises(OrthancUnavailable, match="0020000E"):
        _client().list_series("1.2.3")


def test_downloading_with_rejected_credentials_is_unauthorized(get, tmp_path):
    get.return_value = _response(status_code=401)

    with pytest.raises(OrthancUnauthorized):
        _client().download_study("abc", tmp_path / "dicom")
    assert not (tmp_path / "dicom").exists()


@pytest.mark.parametrize(
    "answer, expected",
    [
        (_response({"Version": "1.12"}), "ok"),
        (_response(status_code=401), "unauthorized"),
        (_response(status_code=503), "unreachable"),
        (requests.ConnectionError("refused"), "unreachable"),
    ],
    ids=["ok", "rejected-credentials", "server-error", "no-connection"],
)
def test_status_names_the_state_instead_of_raising(get, answer, expected):
    if isinstance(answer, Exception):
        get.side_effect = answer
    else:
        get.return_value = answer

    assert _client().status() == expected


def test_study_instance_uid_of_a_study(get):
    get.return_value = _response({"MainDicomTags": {"StudyInstanceUID": "1.2.3"}})

    assert _client().study_instance_uid("abc") == "1.2.3"
    assert get.call_args.args[0] == f"{BASE}/studies/abc"


def test_a_study_without_its_uid_is_unavailable(get):
    get.return_value = _response({"MainDicomTags": {}})

    with pytest.raises(OrthancUnavailable, match="StudyInstanceUID"):
        _client().study_instance_uid("abc")


# --- the study list as the frontend reads it ---


def test_a_study_is_mapped_with_its_modalities_and_viewer_link(get):
    get.return_value = _response(
        [
            {
                "ID": "abc",
                "MainDicomTags": {
                    "StudyInstanceUID": "1.2.3",
                    "StudyDate": "20260101",
                    "StudyDescription": "MR piersi",
                },
                "PatientMainDicomTags": {"PatientID": "P1"},
                "RequestedTags": {"ModalitiesInStudy": "MR\\SEG"},
                "Series": ["s1", "s2"],
            }
        ]
    )

    [study] = _client().list_studies()

    assert study == {
        "orthanc_id": "abc",
        "study_instance_uid": "1.2.3",
        "patient_id": "P1",
        "study_date": "20260101",
        "description": "MR piersi",
        "modalities": ["MR", "SEG"],
        "series_count": 2,
        "viewer_url": "http://public.test/ohif/viewer?StudyInstanceUIDs=1.2.3",
    }


def test_a_study_without_tags_gets_empty_values_and_no_viewer_link(get):
    get.return_value = _response([{"ID": "abc"}])

    [study] = _client().list_studies()

    assert study["modalities"] == []
    assert study["series_count"] == 0
    assert study["viewer_url"] is None


# --- deleting a series (an outdated DICOM SEG) ---


def test_delete_series_deletes_what_the_lookup_finds_as_a_series(post, delete):
    post.return_value = _response(
        [{"Type": "Series", "ID": "orthanc-series"}, {"Type": "Instance", "ID": "orthanc-instance"}]
    )
    delete.return_value = _response()

    _client().delete_series("1.2.3.4")

    assert post.call_args.args[0] == f"{BASE}/tools/lookup"
    assert post.call_args.kwargs["data"] == "1.2.3.4"
    delete.assert_called_once()
    assert delete.call_args.args[0] == f"{BASE}/series/orthanc-series"


def test_delete_series_that_orthanc_does_not_have_deletes_nothing(post, delete):
    post.return_value = _response([])

    _client().delete_series("1.2.3.4")

    delete.assert_not_called()


@pytest.mark.parametrize(
    "answer, error",
    [
        (_response(status_code=401), OrthancUnauthorized),
        (_response(status_code=500), OrthancUnavailable),
        (_response(invalid_json=True), OrthancUnavailable),
        (requests.ConnectionError("refused"), OrthancUnavailable),
    ],
    ids=["rejected-credentials", "server-error", "not-json", "no-connection"],
)
def test_a_failed_series_lookup_is_a_named_error_and_deletes_nothing(post, delete, answer, error):
    if isinstance(answer, Exception):
        post.side_effect = answer
    else:
        post.return_value = answer

    with pytest.raises(error):
        _client().delete_series("1.2.3.4")
    delete.assert_not_called()


def test_delete_without_an_answer_is_unavailable(delete):
    delete.side_effect = requests.Timeout("read timed out")

    with pytest.raises(OrthancUnavailable):
        _client().delete_study("abc")


# --- uploading ---


def test_a_study_archive_is_sent_as_a_zip(post):
    post.return_value = _response({"ID": "abc", "Status": "Success"})

    assert _client().upload_dicom_zip(b"PK...") == {"ID": "abc", "Status": "Success"}
    assert post.call_args.kwargs["headers"]["Content-Type"] == "application/zip"


def test_a_seg_from_the_viewer_is_sent_as_dicom(post):
    post.return_value = _response({"ID": "seg"})

    _client().upload_dicom_bytes(b"DICM")

    assert post.call_args.kwargs["data"] == b"DICM"
    assert post.call_args.kwargs["headers"]["Content-Type"] == "application/dicom"


@pytest.mark.parametrize(
    "answer, error",
    [
        (_response(status_code=401), OrthancUnauthorized),
        (_response(status_code=400), OrthancUnavailable),
        (_response(invalid_json=True), OrthancUnavailable),
        (requests.ConnectionError("refused"), OrthancUnavailable),
        (requests.Timeout("read timed out"), OrthancUnavailable),
    ],
    ids=["rejected-credentials", "refused-file", "not-json", "no-connection", "timeout"],
)
def test_a_failed_upload_is_a_named_error(post, answer, error):
    if isinstance(answer, Exception):
        post.side_effect = answer
    else:
        post.return_value = answer

    with pytest.raises(error):
        _client().upload_dicom_bytes(b"DICM")
