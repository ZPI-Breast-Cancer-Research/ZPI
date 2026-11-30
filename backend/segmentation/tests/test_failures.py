"""The reason of a failed segmentation as the review screen says it (T-01)."""

import pytest
from segmentation.failures import failure_kind


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        # as workers/segmentation/tasks.py writes them
        ("DICOM conversion status niekompletne: no post2 phase", "incomplete"),
        ("DICOM conversion status niejednoznaczne: niejednoznaczne", "ambiguous"),
        ("DICOM conversion status zla_geometria: post1 spacing differs", "geometry"),
        ("Orthanc request /studies/x failed: connection refused", "pacs"),
        ("Study 4 has no Orthanc id", "pacs"),
        ("Environment variable MARIA_SEGMENTATION_MODEL_DIR is not set", "other"),
        ("RuntimeError: CUDA out of memory", "other"),
        ("DICOM conversion status something_new: x", "other"),
        ("", "other"),
    ],
)
def test_failure_kind(error, kind):
    assert failure_kind(error) == kind
