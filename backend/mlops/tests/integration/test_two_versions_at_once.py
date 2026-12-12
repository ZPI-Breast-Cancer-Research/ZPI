"""Two administrators put two versions in use at the same moment (two real transactions)."""

import threading
import time

import pytest
from django.db import connection, transaction
from mlops.models import AnotherVersionInUse, ModelVersion, ModuleUsagePeriod


def _wait_until_blocked(timeout=10):
    """Until another connection of this database waits for a lock."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks JOIN pg_stat_activity USING (pid) "
                "WHERE NOT granted AND datname = current_database()"
            )
            if cursor.fetchone()[0]:
                return
        time.sleep(0.02)
    pytest.fail("the second promotion did not wait for the first one")


@pytest.mark.django_db(transaction=True)
def test_the_first_one_wins_and_the_second_changes_nothing(user):
    old, first, second = (
        ModelVersion.objects.create(module="seg", name="seg", version=version)
        for version in ("old", "first", "second")
    )
    old.put_in_use(user)
    raised = []

    def late():
        try:
            second.put_in_use(user)
        except AnotherVersionInUse as error:
            raised.append(error)
        finally:
            connection.close()

    thread = threading.Thread(target=late)
    with transaction.atomic():
        first.put_in_use(user)
        thread.start()
        _wait_until_blocked()
    thread.join(timeout=10)

    assert len(raised) == 1
    statuses = dict(ModelVersion.objects.filter(module="seg").values_list("version", "status"))
    assert statuses == {"old": "archived", "first": "production", "second": "new"}
    still_open = ModuleUsagePeriod.objects.get(module_version__module="seg", ended_at=None)
    assert still_open.module_version == first
