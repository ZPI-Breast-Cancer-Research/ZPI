"""The admin panel offers a result only the versions of the module that made it."""

import pytest
from django.contrib import admin
from django.test import RequestFactory
from extraction.models import ExtractionResult
from mlops.models import ModelVersion
from segmentation.models import SegmentationResult


@pytest.mark.django_db
@pytest.mark.parametrize(
    "result, field, module",
    [
        (SegmentationResult, "model", "seg"),
        (ExtractionResult, "model", "ext"),
        (ExtractionResult, "ocr_model", "ocr"),
    ],
)
def test_a_result_can_point_only_at_a_version_of_its_module(admin_user, result, field, module):
    for each in ModelVersion.ModuleChoices.values:
        ModelVersion.objects.create(module=each, name=each, version="any")
    request = RequestFactory().get("/")
    request.user = admin_user

    form = admin.site._registry[result].get_form(request)()

    offered = form.fields[field].queryset
    assert offered.exists()
    assert {version.module for version in offered} == {module}


@pytest.mark.django_db
def test_the_search_field_of_a_mask_finds_only_segmentation_versions(admin_client):
    for each in ModelVersion.ModuleChoices.values:
        ModelVersion.objects.create(module=each, name=each, version="any")

    found = admin_client.get(
        "/admin/autocomplete/",
        {"app_label": "segmentation", "model_name": "segmentationresult", "field_name": "model"},
    ).json()

    assert [item["text"] for item in found["results"]] == ["seg vany"]
