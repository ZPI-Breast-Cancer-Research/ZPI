"""Synthetic DICOM for the segmentation worker tests: MR phases and SEGs drawn on them."""

ROWS, COLUMNS, SLICES = 5, 6, 4

AXIAL = [1, 0, 0, 0, 1, 0]


def write_mr_series(directory, study_uid, frame_uid, number, acquisition_time, orientation):
    """One axial 3D MR phase; each voxel holds slice * 100 + row * 10 + column."""
    import numpy as np
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, MRImageStorage, generate_uid

    series_uid = generate_uid()
    sop_uids = []
    for index in range(SLICES):
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = MRImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID = MRImageStorage
        ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = study_uid
        ds.SeriesInstanceUID = series_uid
        ds.FrameOfReferenceUID = frame_uid
        ds.PatientID, ds.PatientName, ds.PatientBirthDate, ds.PatientSex = "P1", "Test^P", "", "F"
        ds.StudyID, ds.StudyDate, ds.StudyTime, ds.AccessionNumber = "1", "20260101", "120000", ""
        ds.ReferringPhysicianName = ""
        ds.Modality, ds.Manufacturer = "MR", "Test"
        ds.SeriesNumber, ds.InstanceNumber = number, index + 1
        ds.ImageType = ["ORIGINAL", "PRIMARY", "OTHER"]
        ds.MRAcquisitionType = "3D"
        ds.AcquisitionTime = acquisition_time
        ds.ImageOrientationPatient = orientation
        ds.ImagePositionPatient = [0, 0, float(index) * 2]
        ds.PixelSpacing = [1.0, 1.0]
        ds.SliceThickness = 2.0
        ds.Rows, ds.Columns = ROWS, COLUMNS
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
        rows, columns = np.mgrid[0:ROWS, 0:COLUMNS]
        ds.PixelData = (index * 100 + rows * 10 + columns).astype(np.uint16).tobytes()
        ds.save_as(directory / f"{number}_{index}.dcm", enforce_file_format=True)
        sop_uids.append(ds.SOPInstanceUID)
    return sop_uids


def seg_on_series(tmp_path, study_dir, series_number, frame_uid=None):
    """A SEG drawn on one series of the study, marking a voxel of its first slice."""
    import highdicom as hd
    import numpy as np
    import pydicom
    from highdicom.sr.coding import CodedConcept

    slices = sorted(
        (pydicom.dcmread(path) for path in study_dir.glob(f"{series_number}_*.dcm")),
        key=lambda ds: ds.InstanceNumber,
    )
    pixels = np.zeros((len(slices), ROWS, COLUMNS), dtype=np.uint8)
    pixels[0, 1, 1] = 1
    seg = hd.seg.Segmentation(
        source_images=slices,
        pixel_array=pixels,
        segmentation_type=hd.seg.SegmentationTypeValues.BINARY,
        segment_descriptions=[
            hd.seg.SegmentDescription(
                segment_number=1,
                segment_label="Lesion",
                segmented_property_category=CodedConcept("49755003", "SCT", "Morphologic"),
                segmented_property_type=CodedConcept("108369006", "SCT", "Tumor"),
                algorithm_type=hd.seg.SegmentAlgorithmTypeValues.MANUAL,
            )
        ],
        series_instance_uid=pydicom.uid.generate_uid(),
        series_number=1000,
        sop_instance_uid=pydicom.uid.generate_uid(),
        instance_number=1,
        manufacturer="Test",
        manufacturer_model_name="Test",
        software_versions="1",
        device_serial_number="1",
    )
    if frame_uid:
        seg.FrameOfReferenceUID = frame_uid
    path = tmp_path / f"seg_{series_number}.dcm"
    seg.save_as(path)
    return path
