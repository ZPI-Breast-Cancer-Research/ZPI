import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("mlops", "0007_extraction_prompt_v7"),
        ("segmentation", "0006_one_result_per_study"),
    ]

    operations = [
        migrations.AddField(
            model_name="modelversion",
            name="base_version",
            field=models.ForeignKey(
                blank=True,
                help_text="The version whose weights this one was fine-tuned from; empty for a full run",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="derived_versions",
                to="mlops.modelversion",
            ),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="weights_path",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Folder with model.json and the nnU-Net weights; empty: SEGMENTATION_MODEL_DIR",
                max_length=500,
            ),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="training_progress",
            field=models.JSONField(
                blank=True, default=dict, help_text='{"epoch", "epochs", "eta_hours"} while it trains'
            ),
        ),
        migrations.CreateModel(
            name="TrainingCase",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "role",
                    models.CharField(
                        choices=[("train", "Train"), ("holdout", "Holdout")], max_length=10
                    ),
                ),
                ("label_path", models.CharField(max_length=500)),
                (
                    "corrected",
                    models.BooleanField(
                        help_text="CORRECTED by a radiologist, not APPROVED as it was"
                    ),
                ),
                (
                    "model_version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="training_set",
                        to="mlops.modelversion",
                    ),
                ),
                (
                    "segmentation",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="training_uses",
                        to="segmentation.segmentationresult",
                    ),
                ),
            ],
            options={
                "db_table": "training_case",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("model_version", "segmentation"), name="uniq_training_case"
                    )
                ],
            },
        ),
    ]
