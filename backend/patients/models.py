from django.db import models


class Study(models.Model):
    """
    Represents a patient study linked with the Orthanc PACS.
    """

    class TrainingRole(models.TextChoices):
        """Where the study's verified mask goes in retraining (ADR 0007); set once, never changed,
        except to EXCLUDED, which is final."""

        TRAIN = "train", "Trening"
        TEST = "test", "Szpitalny zbiór testowy"
        EXCLUDED = "excluded", "Wyłączone z treningu"

    orthanc_path = models.CharField(
        max_length=255, null=True, unique=True, help_text="Orthanc study ID or path"
    )
    training_role = models.CharField(
        max_length=10,
        choices=TrainingRole.choices,
        null=True,
        blank=True,
        help_text="Empty until the first training run after the study is verified",
    )

    class Meta:
        db_table = "studies"

    def __str__(self):
        return f"Study #{self.id} (Orthanc: {self.orthanc_path})"
