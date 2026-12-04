"""Checking an uploaded report against its extension (common/uploads.py)."""

import io

import pytest
from common.uploads import report_content_ok


@pytest.mark.parametrize(
    ("suffix", "content", "ok"),
    [
        (".jpg", b"\xff\xd8\xff\xe0rest", True),
        (".jpeg", b"\xff\xd8\xff\xdbrest", True),
        (".png", b"\x89PNG\r\n\x1a\nrest", True),
        (".txt", "Opis badania: zmiana 5 mm, żółć".encode(), True),
        (".jpg", b"\x89PNG\r\n\x1a\nrest", False),
        (".png", b"%PDF-1.7", False),
        (".txt", b"PK\x03\x04\x00\x00", False),
        (".pdf", b"%PDF-1.7", False),
    ],
    ids=["jpg", "jpeg", "png", "txt", "png-as-jpg", "pdf-as-png", "zip-as-txt", "other-suffix"],
)
def test_the_start_of_the_file_must_match_its_extension(suffix, content, ok):
    assert report_content_ok(io.BytesIO(content), suffix) is ok


def test_the_file_is_rewound_after_the_check():
    upload = io.BytesIO(b"\xff\xd8\xff\xe0rest")

    report_content_ok(upload, ".jpg")

    assert upload.tell() == 0
