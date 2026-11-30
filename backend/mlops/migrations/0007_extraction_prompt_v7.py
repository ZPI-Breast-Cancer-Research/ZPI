from django.db import migrations

# workers/extraction/structuring/prompting.py PROMPT_VERSION before and after the change
OLD, NEW = "v6", "v7"


def set_prompt(old, new):
    def run(apps, schema_editor):
        """The worker runs only the prompt it has: the extraction version in use moves to it."""
        Version = apps.get_model("mlops", "ModelVersion")
        Version.objects.filter(module="ext", status="production", prompt_version=old).update(
            prompt_version=new
        )

    return run


class Migration(migrations.Migration):

    dependencies = [
        ("mlops", "0006_extraction_version_config"),
    ]

    operations = [
        migrations.RunPython(set_prompt(OLD, NEW), set_prompt(NEW, OLD)),
    ]
