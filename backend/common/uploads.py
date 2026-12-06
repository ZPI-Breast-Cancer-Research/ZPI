"""Limits for uploaded files, so one upload cannot fill the server's memory or disk.

The gateway refuses bodies over the same sizes first (infra/gateway/shared/app.conf.template); these
checks hold without it too (a dev port, a misconfigured proxy). Django keeps an upload over
FILE_UPLOAD_MAX_MEMORY_SIZE in a temporary file, so the views read files in parts or hand the
file object on, never the whole file into memory.
"""

from rest_framework import status
from rest_framework.response import Response

MB = 1024 * 1024

# one study as a ZIP: a breast MRI is a few hundred MB
ARCHIVE_MAX_BYTES = 2048 * MB
# what Orthanc would unpack: a ZIP bomb is small but huge inside
ARCHIVE_MAX_MEMBERS = 20_000
ARCHIVE_MAX_UNPACKED_BYTES = 8 * 1024 * MB
# a photographed or scanned report, or its text
REPORT_MAX_BYTES = 20 * MB
# the corrected mask from the viewer (DICOM SEG, one bit per voxel)
SEG_MAX_BYTES = 200 * MB

# what a report file must start with, by its extension (the extension alone proves nothing)
_REPORT_MAGIC = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
}
# text: no NUL bytes in the first part (a binary file renamed to .txt has them)
_TEXT_SNIFF_BYTES = 8192


def too_large(what: str, limit: int) -> Response:
    return Response(
        {"code": "too_large", "detail": f"{what} jest za duży (limit {limit // MB} MB)."},
        status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    )


def report_content_ok(upload, suffix: str) -> bool:
    """Whether the start of the file matches its extension (.jpg/.png image, .txt text)."""
    head = upload.read(_TEXT_SNIFF_BYTES)
    upload.seek(0)
    if suffix == ".txt":
        return b"\x00" not in head
    return head.startswith(_REPORT_MAGIC.get(suffix, (b"\x00\x00invalid",)))
