"""0014 leaves one version in use per module before the database starts to require it."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("mlops", "0013_model_version_gate")]
AFTER = [("mlops", "0014_one_version_in_use")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_the_version_put_in_use_last_stays_and_the_others_are_archived():
    # Arrange
    now = timezone.now()
    Version = _migrate(BEFORE).get_model("mlops", "ModelVersion")
    Version.objects.all().delete()

    def in_use(module, version, days_ago):
        row = Version.objects.create(
            module=module, name=module, version=version, status="production"
        )
        if days_ago is not None:
            row.periods.create(started_at=now - timedelta(days=days_ago))
        return row

    restored = in_use("seg", "1", days_ago=1)  # an older row, but in use again since yesterday
    replaced = in_use("seg", "2", days_ago=30)
    no_period = in_use("seg", "3", days_ago=None)
    only = in_use("ext", "1", days_ago=30)

    # Act
    apps = _migrate(AFTER)

    # Assert
    Version = apps.get_model("mlops", "ModelVersion")
    Period = apps.get_model("mlops", "ModuleUsagePeriod")
    statuses = dict(Version.objects.values_list("pk", "status"))
    assert statuses == {
        restored.pk: "production",
        replaced.pk: "archived",
        no_period.pk: "archived",
        only.pk: "production",
    }
    still_open = Period.objects.filter(ended_at=None).values_list("module_version_id", flat=True)
    assert set(still_open) == {restored.pk, only.pk}

    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
