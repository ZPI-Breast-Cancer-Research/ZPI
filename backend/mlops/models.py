from django.db import IntegrityError, models, transaction
from django.utils import timezone


class AnotherVersionInUse(Exception):
    """Another version of the module was put in use at the same moment."""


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

    # module seg: when and on how many studies it was trained is in the run (``trained_by``)
    weights_uri = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text=(
            "s3://models/seg/<version>/ with weights_manifest.json; empty: SEGMENTATION_MODEL_DIR"
        ),
    )

    dataset = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text=(
            "Set the version was trained on and its metrics were computed on; written by the worker"
        ),
    )
    # Keys depend on the module (docs/database.md): seg: dice, hd95, iou, dice_small,
    # volume_error_pct, hospital (ADR 0009: scores on the run's hospital test studies);
    # ocr: cer, word_error, worst_cer, mean_confidence, seconds_per_page; ext: field_accuracy, f1.
    metrics = models.JSONField(default=dict, blank=True)
    metrics_cases = models.PositiveIntegerField(null=True, blank=True)
    # seg, ADR 0009: the quality gate of a fine-tuned version, [{rule, threshold, value, baseline,
    # studyNumber, passed}] as the frontend's GateCheck; null: not computed
    gate = models.JSONField(null=True, blank=True)
    mlflow_run_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # not "model_versions": MLflow keeps its own table of that name in the same database
        db_table = "module_version"
        constraints = [
            models.UniqueConstraint(fields=["module", "version"], name="uniq_module_version"),
            models.UniqueConstraint(
                fields=["module"],
                condition=models.Q(status="production"),
                name="one_version_in_use",
                violation_error_message="Inna wersja tego modułu jest już w użyciu.",
            ),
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
        AnotherVersionInUse when someone else did the same with another version in the meantime
        (the database allows one version in use per module); then nothing changes.
        """
        try:
            self._put_in_use(user, reason)
        except IntegrityError as error:
            raise AnotherVersionInUse(f"{self.module} v{self.version}") from error

    def _put_in_use(self, user, reason: str) -> None:
        now = timezone.now()
        with transaction.atomic():
            # Locked and read once: both updates below then mean the same version. A second person
            # waits here, finds it already replaced, and the constraint stops the save.
            replaced = list(
                ModelVersion.objects.filter(
                    module=self.module, status=self.StatusChoices.PRODUCTION
                )
                .exclude(pk=self.pk)
                .select_for_update()
            )
            ModuleUsagePeriod.objects.filter(
                module_version__in=replaced, ended_at__isnull=True
            ).update(ended_at=now)
            ModelVersion.objects.filter(pk__in=[version.pk for version in replaced]).update(
                status=self.StatusChoices.ARCHIVED
            )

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


class TrainingRun(models.Model):
    """One fine-tuning of a module, from the start button to its end (ADR 0006).

    The version it trains exists in the registry only once its weights are published
    (ADR 0005): until then the run holds the planned name in ``version``.
    """

    class StatusChoices(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    class TriggerChoices(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULED = "scheduled", "Scheduled"

    ACTIVE = (StatusChoices.QUEUED, StatusChoices.RUNNING)

    module = models.CharField(
        max_length=10,
        choices=ModelVersion.ModuleChoices.choices,
        default=ModelVersion.ModuleChoices.SEG,
    )
    status = models.CharField(
        max_length=20, choices=StatusChoices.choices, default=StatusChoices.QUEUED
    )
    version = models.CharField(max_length=50, help_text="Name of the version the run publishes")
    base_version = models.ForeignKey(
        ModelVersion,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="training_runs",
        help_text="The version in use when the run started",
    )
    result_version = models.OneToOneField(
        ModelVersion,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="trained_by",
        help_text="The version the run published",
    )
    trigger = models.CharField(
        max_length=20, choices=TriggerChoices.choices, default=TriggerChoices.MANUAL
    )
    requested_by = models.ForeignKey(
        "users.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="training_runs"
    )
    celery_task_id = models.CharField(max_length=64, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    epoch = models.PositiveIntegerField(null=True, blank=True)
    epochs = models.PositiveIntegerField(null=True, blank=True)
    error = models.TextField(blank=True, default="", help_text="Why the run failed")

    class Meta:
        db_table = "training_run"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["module"],
                condition=models.Q(status__in=["queued", "running"]),
                name="one_active_training_run",
            ),
        ]

    def __str__(self):
        return f"{self.module} run {self.pk} ({self.status}) -> {self.version}"

    @property
    def active(self) -> bool:
        return self.status in self.ACTIVE


class TrainingCase(models.Model):
    """One study in the frozen set of a training run (ADR 0007).

    Written when the run starts; the training worker fills in the sums of the files it used, or
    why it left the case out. A deleted study keeps its row without the study, so the version
    still says how many cases it was trained and tested on.
    """

    class RoleChoices(models.TextChoices):
        TRAIN = "train", "Train"
        TEST = "test", "Test"

    run = models.ForeignKey(TrainingRun, on_delete=models.CASCADE, related_name="cases")
    study = models.ForeignKey(
        "patients.Study",
        null=True,
        on_delete=models.SET_NULL,
        related_name="training_cases",
    )
    role = models.CharField(max_length=10, choices=RoleChoices.choices)
    mask_status = models.CharField(max_length=20, help_text="APPROVED or CORRECTED when frozen")
    accepted_path = models.CharField(max_length=500, help_text="The mask in the masks bucket")
    mask_sha256 = models.CharField(max_length=64, blank=True, default="")
    images_sha256 = models.JSONField(
        default=dict, blank=True, help_text="Channel -> SHA-256 of the exported NIfTI"
    )
    excluded_reason = models.TextField(
        blank=True, default="", help_text="Why the export left the case out of this run"
    )

    class Meta:
        db_table = "training_case"
        constraints = [
            models.UniqueConstraint(fields=["run", "study"], name="uniq_training_case"),
        ]

    def __str__(self):
        return f"run {self.run_id}: study {self.study_id} ({self.role})"
