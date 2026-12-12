from django.db import migrations, models
from django.db.models import F, Max, Q
from django.utils import timezone


def keep_the_last_one_put_in_use(apps, schema_editor):
    """The constraint needs one version in use per module. Where a database has more (two
    promotions at the same moment, demo data beside a real version), the one put in use last
    stays; the others are archived and their usage periods end."""
    Version = apps.get_model("mlops", "ModelVersion")
    Period = apps.get_model("mlops", "ModuleUsagePeriod")
    in_use = Version.objects.filter(status="production")
    for module in set(in_use.values_list("module", flat=True)):
        last = (
            in_use.filter(module=module)
            .annotate(since=Max("periods__started_at", filter=Q(periods__ended_at=None)))
            .order_by(F("since").desc(nulls_last=True), "-id")
            .first()
        )
        others = list(in_use.filter(module=module).exclude(pk=last.pk).values_list("pk", flat=True))
        Period.objects.filter(module_version__in=others, ended_at=None).update(
            ended_at=timezone.now()
        )
        Version.objects.filter(pk__in=others).update(status="archived")


class Migration(migrations.Migration):
    dependencies = [
        ("mlops", "0013_model_version_gate"),
    ]

    operations = [
        migrations.RunPython(keep_the_last_one_put_in_use, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "production")),
                fields=("module",),
                name="one_version_in_use",
                violation_error_message="Inna wersja tego modułu jest już w użyciu.",
            ),
        ),
        # never filled in; the training run has the same facts (trained_by)
        migrations.RemoveField(model_name="modelversion", name="celery_task_id"),
        migrations.RemoveField(model_name="modelversion", name="trained_at"),
        migrations.RemoveField(model_name="modelversion", name="training_cases"),
    ]
