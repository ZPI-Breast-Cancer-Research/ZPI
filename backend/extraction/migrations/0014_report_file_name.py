from django.db import migrations, models


class Migration(migrations.Migration):
    """The uploaded file name gets its own column; new storage keys no longer carry it.

    Existing reports keep their keys (the objects are not moved) and display_name falls back
    to the end of the key, so no data migration is needed.
    """

    dependencies = [
        ("extraction", "0013_remove_result_and_provenance"),
    ]

    operations = [
        migrations.AddField(
            model_name="extractionresult",
            name="file_name",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
