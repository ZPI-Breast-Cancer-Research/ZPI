import pytest

from workers.segmentation.tests.factories import COLUMNS, ROWS, seg_on_series, write_mr_series


@pytest.mark.parametrize(
    "orientation",
    [
        pytest.param([1, 0, 0, 0, 1, 0], id="training-layout-flips-axis-1"),
        pytest.param([-1, 0, 0, 0, -1, 0], id="duke-flips-axis-0"),
    ],
)
def test_dicom_seg_marks_the_same_source_voxel_as_the_nifti_mask(tmp_path, orientation):
    # Arrange
    import highdicom as hd
    import nibabel as nib
    import numpy as np
    from pydicom.uid import generate_uid

    from workers.segmentation.conversion import (
        APPROVED_SEG_SERIES_DESCRIPTION,
        Status,
        convert_nifti_to_dicom_seg,
        convert_study,
    )

    study_dir = tmp_path / "dicom"
    study_dir.mkdir()
    study_uid, frame_uid = generate_uid(), generate_uid()
    pre_sops = write_mr_series(study_dir, study_uid, frame_uid, 1, "120000", orientation)
    write_mr_series(study_dir, study_uid, frame_uid, 2, "120100", orientation)
    write_mr_series(study_dir, study_uid, frame_uid, 3, "120200", orientation)

    converted = convert_study(study_dir, "case", tmp_path / "nifti")
    assert converted.status is Status.OK
    pre = nib.load(converted.nifti["pre"])
    voxel = (1, 0, 2)
    code = int(np.asarray(pre.dataobj)[voxel])
    source_slice, source_row, source_column = code // 100, code // 10 % 10, code % 10

    mask = np.zeros(pre.shape, dtype=np.uint8)
    mask[voxel] = 1
    mask_path = tmp_path / "mask.nii.gz"
    nib.save(nib.Nifti1Image(mask, pre.affine), mask_path)

    # Act
    written = convert_nifti_to_dicom_seg(study_dir, mask_path, tmp_path / "seg.dcm")

    # Assert
    seg = hd.seg.segread(written.path)
    assert seg.SeriesDescription == APPROVED_SEG_SERIES_DESCRIPTION
    assert seg.SegmentSequence[0].SegmentAlgorithmType == "MANUAL"
    assert (seg.SeriesInstanceUID, seg.SOPInstanceUID) == (
        written.series_instance_uid,
        written.sop_instance_uid,
    )
    frames = seg.pixel_array.reshape(-1, ROWS, COLUMNS)  # a single frame comes back as 2D
    marked = [
        (frame, item)
        for frame, item in zip(frames, seg.PerFrameFunctionalGroupsSequence, strict=True)
        if frame.any()
    ]
    assert len(marked) == 1
    frame, item = marked[0]
    source_sop = item.DerivationImageSequence[0].SourceImageSequence[0].ReferencedSOPInstanceUID
    assert source_sop == pre_sops[source_slice]
    assert [tuple(map(int, rc)) for rc in zip(*np.nonzero(frame), strict=True)] == [
        (source_row, source_column)
    ]


# --- a mask in the model input layout from a DICOM SEG -------------------------------------------


def _three_phases(tmp_path, orientation=None):
    """A study of three phases; returns its directory and the `pre` NIfTI from convert_study."""
    import nibabel as nib
    from pydicom.uid import generate_uid

    from workers.segmentation.conversion import Status, convert_study

    orientation = orientation or [1, 0, 0, 0, 1, 0]
    study_dir = tmp_path / "dicom"
    study_dir.mkdir()
    study_uid, frame_uid = generate_uid(), generate_uid()
    for number, time in ((1, "120000"), (2, "120100"), (3, "120200")):
        write_mr_series(study_dir, study_uid, frame_uid, number, time, orientation)
    converted = convert_study(study_dir, "case", tmp_path / "nifti")
    assert converted.status is Status.OK
    return study_dir, nib.load(converted.nifti["pre"])


def _asymmetric_mask(shape):
    """Voxels on two slices only, none of them mirrored: a wrong flip or slice order moves them."""
    import numpy as np

    mask = np.zeros(shape, dtype=np.uint8)
    mask[0, 1, 0] = mask[1, 1, 0] = mask[4, 2, 3] = 1
    return mask


@pytest.mark.parametrize(
    "orientation",
    [
        pytest.param([1, 0, 0, 0, 1, 0], id="training-layout-flips-axis-1"),
        pytest.param([-1, 0, 0, 0, -1, 0], id="duke-flips-axis-0"),
    ],
)
def test_a_seg_comes_back_as_the_mask_it_was_written_from(tmp_path, orientation):
    # Arrange: the model's mask written as a SEG, as segmentation.run does
    import nibabel as nib
    import numpy as np

    from workers.segmentation.conversion import (
        convert_dicom_seg_to_nifti,
        convert_nifti_to_dicom_seg,
    )

    study_dir, pre = _three_phases(tmp_path, orientation)
    mask = _asymmetric_mask(pre.shape)
    nib.save(nib.Nifti1Image(mask, pre.affine), tmp_path / "mask.nii.gz")
    seg = convert_nifti_to_dicom_seg(study_dir, tmp_path / "mask.nii.gz", tmp_path / "seg.dcm")

    # Act
    written = convert_dicom_seg_to_nifti(seg.path, study_dir, tmp_path / "back.nii.gz")

    # Assert: the same voxels on the grid of the model's NIfTI
    back = nib.load(written)
    assert np.array_equal(np.asarray(back.dataobj), mask)
    assert np.allclose(back.affine, pre.affine)


def test_a_seg_drawn_on_another_phase_is_refused(tmp_path):
    # Arrange: today's viewer paints on `post`, which shares the frame of reference with `pre`
    from workers.segmentation.conversion import GeometryError, convert_dicom_seg_to_nifti

    study_dir, _ = _three_phases(tmp_path)
    seg_on_post = seg_on_series(tmp_path, study_dir, series_number=2)

    # Act / Assert
    with pytest.raises(GeometryError, match="pre"):
        convert_dicom_seg_to_nifti(seg_on_post, study_dir, tmp_path / "back.nii.gz")
    assert not (tmp_path / "back.nii.gz").exists()


def test_a_seg_of_another_study_is_refused(tmp_path):
    # Arrange
    from pydicom.uid import generate_uid

    from workers.segmentation.conversion import GeometryError, convert_dicom_seg_to_nifti

    study_dir, _ = _three_phases(tmp_path)
    foreign = seg_on_series(tmp_path, study_dir, series_number=1, frame_uid=generate_uid())

    # Act / Assert
    with pytest.raises(GeometryError, match="frame of reference"):
        convert_dicom_seg_to_nifti(foreign, study_dir, tmp_path / "back.nii.gz")
