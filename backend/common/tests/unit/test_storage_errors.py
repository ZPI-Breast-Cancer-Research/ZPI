"""Whatever goes wrong with MinIO / S3 ends in StorageError, a missing object in ObjectNotFound.

The views and workers catch these two, so a storage outage gives the API's 502 "try again"
and a missing file a 404, never a raw boto exception.
"""

from unittest import mock

import pytest
from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import ClientError, EndpointConnectionError
from common import storage
from common.errors import ObjectNotFound, StorageError


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetObject")


@pytest.fixture
def client():
    client = mock.Mock()
    with mock.patch.object(storage, "s3_client", return_value=client):
        yield client


# --- configuration ---


def test_storage_without_its_settings_says_which_are_missing(monkeypatch):
    storage.s3_client.cache_clear()
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://minio:9000")
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)

    try:
        with pytest.raises(StorageError, match="AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY"):
            storage.s3_client()
    finally:
        storage.s3_client.cache_clear()


# --- errors ---


@pytest.mark.parametrize("code", ["NoSuchKey", "404", "NotFound", "NoSuchBucket"])
def test_a_missing_object_is_object_not_found(client, code):
    client.get_object.side_effect = _client_error(code)

    with pytest.raises(ObjectNotFound, match="masks/7/mask.nii.gz"):
        storage.get_bytes("masks", "7/mask.nii.gz")


def test_another_refusal_is_a_storage_error_not_a_missing_object(client):
    client.get_object.side_effect = _client_error("AccessDenied")

    with pytest.raises(StorageError) as raised:
        storage.get_bytes("masks", "7/mask.nii.gz")
    assert not isinstance(raised.value, ObjectNotFound)
    assert "AccessDenied" in str(raised.value)


def test_no_connection_is_a_storage_error_that_says_what_was_being_done(client, tmp_path):
    client.upload_file.side_effect = EndpointConnectionError(endpoint_url="http://minio:9000")
    path = tmp_path / "mask.nii.gz"

    with pytest.raises(StorageError, match="upload of .*mask.nii.gz to masks/7/mask.nii.gz"):
        storage.upload_file(path, "masks", "7/mask.nii.gz")


def test_a_failed_transfer_is_a_storage_error(client, tmp_path):
    client.download_file.side_effect = S3UploadFailedError("transfer broke")

    with pytest.raises(StorageError, match="download of masks/7/mask.nii.gz"):
        storage.download_file("masks", "7/mask.nii.gz", tmp_path / "mask.nii.gz")


def test_a_failed_listing_while_deleting_a_prefix_is_a_storage_error(client):
    client.get_paginator.return_value.paginate.side_effect = EndpointConnectionError(
        endpoint_url="http://minio:9000"
    )

    with pytest.raises(StorageError, match="delete of masks/7/"):
        storage.delete_prefix("masks", "7/")
    client.delete_objects.assert_not_called()


@pytest.mark.parametrize(
    "failure, expected",
    [
        (None, True),
        (EndpointConnectionError(endpoint_url="http://minio:9000"), False),
        (_client_error("AccessDenied"), False),
    ],
    ids=["reachable", "no-connection", "refused"],
)
def test_is_avaible_answers_instead_of_raising(client, failure, expected):
    client.list_buckets.side_effect = failure

    assert storage.is_avaible() is expected


def test_is_avaible_without_settings_is_false(monkeypatch):
    monkeypatch.setattr(storage, "s3_client", mock.Mock(side_effect=StorageError("not configured")))

    assert storage.is_avaible() is False


# --- calls that work ---


def test_get_bytes_reads_the_object_body(client):
    client.get_object.return_value = {"Body": mock.Mock(read=mock.Mock(return_value=b"DICM"))}

    assert storage.get_bytes("reports", "x/opis.jpg") == b"DICM"
    client.get_object.assert_called_once_with(Bucket="reports", Key="x/opis.jpg")


def test_put_bytes_sends_the_content_type_only_when_given(client):
    storage.put_bytes(b"{}", "reports", "x/a.json", content_type="application/json")
    storage.put_bytes(b"{}", "reports", "x/b.json")

    first, second = client.put_object.call_args_list
    assert first.kwargs["ContentType"] == "application/json"
    assert "ContentType" not in second.kwargs


def test_download_file_returns_the_path_it_wrote(client, tmp_path):
    path = tmp_path / "mask.nii.gz"

    assert storage.download_file("masks", "7/mask.nii.gz", path) == path
    client.download_file.assert_called_once_with("masks", "7/mask.nii.gz", str(path))
