"""Why a segmentation failed, as a code the review screen can say in Polish (T-01).

The worker stores the reason as text in ``SegmentationResult.error`` (workers/segmentation/tasks.py,
``_fail``). The doctor needs to know what kind of problem it is, not the exception; the text stays
in the database and in the worker's log for us.
"""

# workers/segmentation/conversion.py Status, as the worker writes it:
# "DICOM conversion status <status>: <details>"
_CONVERSION = {
    "niekompletne": "incomplete",  # a dynamic phase the model needs is missing
    "niejednoznaczne": "ambiguous",  # which series is which phase cannot be told
    "zla_geometria": "geometry",  # the phases do not lie on one grid
}


def failure_kind(error: str) -> str:
    """incomplete, ambiguous, geometry, pacs (Orthanc did not answer) or other."""
    if error.startswith("DICOM conversion status "):
        status = error.removeprefix("DICOM conversion status ").split(":", 1)[0].strip()
        return _CONVERSION.get(status, "other")
    # patients/orthanc_client.py: "Orthanc request ... failed", "... has no Orthanc id"
    if "Orthanc" in error:
        return "pacs"
    return "other"
