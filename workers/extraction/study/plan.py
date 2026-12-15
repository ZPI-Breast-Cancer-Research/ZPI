"""What is run: models, sets and stages. Fixed before the first run (experiments/PROTOCOL.md)."""

from dataclasses import dataclass

from ..errors import ExtractionError

CONTEXT = 8192


class StudyError(ExtractionError):
    """The study cannot go on; the message says what to do."""


@dataclass(frozen=True)
class ModelFile:
    repo: str  # on huggingface.co, and the folder in LM Studio's models directory
    name: str
    sha256: str
    size: int

    @property
    def path(self) -> str:
        return f"{self.repo}/{self.name}"


@dataclass(frozen=True)
class Model:
    key: str
    label: str
    file: ModelFile
    extra: tuple[ModelFile, ...] = ()


MODELS = (
    Model(
        "qwen",
        "Qwen3-4B",
        ModelFile(
            "lmstudio-community/Qwen3-4B-Instruct-2507-GGUF",
            "Qwen3-4B-Instruct-2507-Q6_K.gguf",
            "a106607decc709a2269d1d7b1d30c8e574cc5a1669d20ce36f8f5d7a3885c575",
            3306260928,
        ),
    ),
    Model(
        "bielik",
        "Bielik 4.5B",
        ModelFile(
            "second-state/Bielik-4.5B-v3.0-Instruct-GGUF",
            "Bielik-4.5B-v3.0-Instruct-Q6_K.gguf",
            "4bfc04bdfc0307a6d83c86f519d98de3d8957d84470ccdcb027ef7c5d5731300",
            3909542912,
        ),
    ),
    Model(
        "gemma",
        "Gemma 3 4B",
        ModelFile(
            "lmstudio-community/gemma-3-4b-it-GGUF",
            "gemma-3-4b-it-Q6_K.gguf",
            "336b1863be6079c176c18b21db335d0f9e49d6525ff37e92ec8a7ee059e5a3ac",
            3190603936,
        ),
        extra=(
            ModelFile(
                "lmstudio-community/gemma-3-4b-it-GGUF",
                "mmproj-model-f16.gguf",
                "8c0fb064b019a6972856aaae2c7e4792858af3ca4561be2dbf649123ba6c40cb",
                851251104,
            ),
        ),
    ),
)

TUNING = ("real_dev", "synthetic_dev", "synthetic_v1")
TEST = ("real_test", "synthetic_test")


CURRENT, REFERENCE = "current", "v8"  # prompts: the one of this code and study/prompt_v8.json


@dataclass(frozen=True)
class Run:
    model: Model
    dataset: str
    repeat: int
    prompt: str = CURRENT

    @property
    def name(self) -> str:
        name = f"{self.model.key}__{self.dataset}__r{self.repeat}"
        return name if self.prompt == CURRENT else f"{name}__{self.prompt}"


def runs(stage: str) -> list[Run]:
    """In the order they are made: one model at a time, so each is loaded once."""
    if stage == "baseline":
        sets = [(d, 1) for d in TUNING] + [(d, r) for r in (2, 3) for d in TUNING[:2]]
    elif stage == "tuning":  # one iteration: a changed prompt
        sets = [(d, 1) for d in TUNING[:2]]
    elif stage == "final":  # the frozen prompt and the reference on the same reports
        return [Run(m, d, 1, p) for m in MODELS for p in (CURRENT, REFERENCE) for d in TEST]
    else:
        raise StudyError(f"Unknown stage {stage!r}")
    return [Run(model, dataset, repeat) for model in MODELS for dataset, repeat in sets]
