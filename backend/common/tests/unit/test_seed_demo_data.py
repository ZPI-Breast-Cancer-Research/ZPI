import pytest
from common.management.commands.seed_demo_data import Command
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from mlops.models import ModelVersion


@pytest.mark.django_db
def test_seed_demo_data_refuses_to_run_in_production(settings):
    settings.PRODUCTION = True
    with pytest.raises(CommandError, match="DJANGO_PRODUCTION"):
        call_command("seed_demo_data")
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
def test_demo_versions_leave_a_real_version_in_use_alone():
    admin = get_user_model().objects.create_user(username="demo.admin", password="x")
    real = ModelVersion.objects.get(module="ext", status="production")  # mlops 0006

    for _ in range(2):  # the command can be run again without --reset
        versions = Command()._seed_model_versions({"demo.admin": admin})

    real.refresh_from_db()
    assert real.status == "production"
    assert versions["ext_production"].status == "archived"
    assert versions["seg_production"].status == "production"
