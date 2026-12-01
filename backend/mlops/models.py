from django.db import models, transaction
from django.utils import timezone


class ModelVersion(models.Model):
    """A version of one processing module: segmentation model, OCR, or report extraction."""

    class ModuleChoices(models.TextChoices):
        SEG = "seg", "SEG"
        EXT = "ext", "EXT"
        OCR = "ocr", "OCR"

    class StatusChoices(models.TextChoices):
        NEW = "new", "New"  # a draft: can still be edited, not proposed yet
        TRAINING = "training", "Training"
        CANDIDATE = "candidate", "Candidate"  # proposed, waits for a decision
        PRODUCTION = "production", "Production"
        ARCHIVED = "archived", "Archived"
        REJECTED = "rejected", "Rejected"

    module = models.CharField(
        max_length=3,
        choices=ModuleChoices.choices,
        default=ModuleChoices.SEG,
    )
    name = models.CharField(max_length=100)
    version = models.CharField(max_length=50)

    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.NEW,
    )

    proposed_by = models.ForeignKey(
        "users.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="proposed_versions",
    )
    proposed_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(
        blank=True, default="", help_text="Reason of the proposal or the decision"
    )
    restore = models.BooleanField(
        default=False, help_text="The proposal brings back an archived version"
    )
    decided_by = models.ForeignKey("users.User", null=True, blank=True, on_delete=models.SET_NULL)

    # module ocr: the engine and how it reads a page
    ocr_engine = models.CharField(max_length=50, blank=True, default="")
    ocr_settings = models.JSONField(
        default=dict,
        blank=True,
        help_text='{"lang", "orientation", "unwarp", "detect_orientation"}',
    )

    # module ext: the LLM, the prompt and the few-shot examples, one configuration
    llm_model = models.CharField(max_length=200, blank=True, default="")
    prompt_version = models.CharField(max_length=20, blank=True, default="")
    structured_output = models.BooleanField(
        default=True, help_text="The LLM is forced to answer in the form schema"
    )
    few_shot_examples = models.JSONField(
        default=list,
        blank=True,
        help_text='[{"report", "output", "report_id"?}]; the whole set goes into the prompt',
    )

    trained_at = models.DateTimeField(null=True, blank=True)
    training_cases = models.PositiveIntegerField(null=True, blank=True)
    celery_task_id = models.CharField(max_length=64, blank=True, default="")

    # module seg, active learning (docs/active-learning.md)
    base_version = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="derived_versions",
        help_text="The version whose weights this one was fine-tuned from; empty for a full run",
    )
    weights_path = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Folder with model.json and the nnU-Net weights; empty: SEGMENTATION_MODEL_DIR",
    )
    training_progress = models.JSONField(
        default=dict, blank=True, help_text='{"epoch", "epochs", "eta_hours"} while it trains'
    )

    dataset = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text=(
            "Set the version was trained on and its metrics were computed on; written by the worker"
        ),
    )
    # Keys depend on the module (docs/database.md): seg: dice, iou, dice_small, volume_error_pct;
    # ocr: cer, word_error, worst_cer, mean_confidence, seconds_per_page; ext: field_accuracy, f1.
    metrics = models.JSONField(default=dict, blank=True)
    metrics_cases = models.PositiveIntegerField(null=True, blank=True)
    mlflow_run_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # not "model_versions": MLflow keeps its own table of that name in the same database
        db_table = "module_version"
        constraints = [
            models.UniqueConstraint(fields=["module", "version"], name="uniq_module_version"),
        ]

    def __str__(self):
        return f"{self.module} v{self.version}"

    @property
    def editable(self) -> bool:
        """Only a draft can change; from the proposal on a version stays as it is."""
        return self.status == self.StatusChoices.NEW

    def put_in_use(self, user, reason: str = "") -> None:
        """Make this the version in use of its module and retire the one it replaces.

        The status and the usage periods change together, so they cannot disagree.
        """
        now = timezone.now()
        with transaction.atomic():
            replaced = ModelVersion.objects.filter(
                module=self.module, status=self.StatusChoices.PRODUCTION
            ).exclude(pk=self.pk)
            ModuleUsagePeriod.objects.filter(
                module_version__in=replaced, ended_at__isnull=True
            ).update(ended_at=now)
            replaced.update(status=self.StatusChoices.ARCHIVED)

            self.status = self.StatusChoices.PRODUCTION
            self.decided_by = user
            self.reason = reason
            self.save()
            if not self.periods.filter(ended_at__isnull=True).exists():
                self.periods.create(started_at=now, decided_by=user)


class ModuleUsagePeriod(models.Model):
    """When a version was in use. A restored version has more than one period."""

    module_version = models.ForeignKey(
        ModelVersion, on_delete=models.CASCADE, related_name="periods"
    )
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(
        null=True, blank=True, help_text="Empty while the version is in use"
    )
    decided_by = models.ForeignKey("users.User", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        db_table = "module_usage_period"
        ordering = ["started_at"]

    def __str__(self):
        return (
            f"{self.module_version} {self.started_at:%Y-%m-%d} – {self.ended_at:%Y-%m-%d}"
            if self.ended_at
            else f"{self.module_version} since {self.started_at:%Y-%m-%d}"
        )


class TrainingCase(models.Model):
    """A verified mask a segmentation version was trained or evaluated on, frozen at the start.

    A mask in no version's set is new data; their count starts the retraining
    (mlops/retraining.py). A study is in the holdout for good (``retraining.role``), so a
    later version never trains on what an earlier one was judged by.
    """

    class RoleChoices(models.TextChoices):
        TRAIN = "train", "Train"
        HOLDOUT = "holdout", "Holdout"

    model_version = models.ForeignKey(
        ModelVersion, on_delete=models.CASCADE, related_name="training_set"
    )
    segmentation = models.ForeignKey(
        "segmentation.SegmentationResult", on_delete=models.CASCADE, related_name="training_uses"
    )
    role = models.CharField(max_length=10, choices=RoleChoices.choices)
    # the mask as it was at the start; a later reopen does not change what the version saw
    label_path = models.CharField(max_length=500)
    corrected = models.BooleanField(help_text="CORRECTED by a radiologist, not APPROVED as it was")

    class Meta:
        db_table = "training_case"
        constraints = [
            models.UniqueConstraint(
                fields=["model_version", "segmentation"], name="uniq_training_case"
            ),
        ]

    def __str__(self):
        return f"{self.model_version} {self.role} {self.segmentation_id}"
