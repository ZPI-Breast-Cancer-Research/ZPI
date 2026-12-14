"""The report sets of the study by name, checked against the checksums written here."""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from ..evaluation import load_gold, load_transcripts
from ..schema import EkstrakcjaBadania
from .plan import StudyError

SPLIT_FILE = "ground_truth_split.json"
# name -> (directory under data/, directory with plan.json, checksum of texts and gold)
SETS = {
    "real_dev": ("ground_truth", None, "52270b0cf5792513"),
    "real_test": ("ground_truth", None, "2a8fe80f229fd6da"),
    "synthetic_dev": ("synthetic_dev/dev", "synthetic_dev", "68fe6a8cf18830f3"),
    "synthetic_test": ("synthetic_test/test", "synthetic_test", "9dda054d580704d3"),
    "synthetic_v1": ("synthetic", None, "820f6455018f2274"),
}
SPLITS = {"real_dev": "tuning", "real_test": "test"}


@dataclass
class Dataset:
    name: str
    gold: dict[str, EkstrakcjaBadania]
    texts: dict[str, str]
    sha: str
    # style, author and planned category of the synthetic reports
    about: dict[str, dict[str, str]] = field(default_factory=dict)


def load(name: str, data_root: Path, *, check: bool = True) -> Dataset:
    directory, plan_dir, expected = SETS[name]
    folder = data_root / directory
    if not folder.is_dir():
        raise StudyError(f"No {folder}; give the data folder with --data-root")
    gold, texts = load_gold(folder), load_transcripts(folder)
    if name in SPLITS:
        split = json.loads((data_root / SPLIT_FILE).read_text(encoding="utf-8"))
        prefixes = tuple(split[SPLITS[name]])
        gold = {k: v for k, v in gold.items() if k.split("_")[0] in prefixes}
        texts = {k: v for k, v in texts.items() if k in gold}
    if not gold or gold.keys() != texts.keys():
        raise StudyError(f"{name}: texts and gold files do not match")
    sha = checksum(data_root, folder, list(gold))
    if check and sha != expected:
        raise StudyError(f"{name}: the files changed (checksum {sha}, expected {expected})")
    about = {}
    if plan_dir:
        plan = json.loads((data_root / plan_dir / "plan.json").read_text(encoding="utf-8"))
        about = {
            s["id"]: {k: s[k] for k in ("style", "author", "category")}
            for s in plan["scenarios"]
            if s["id"] in gold
        }
    return Dataset(name, gold, texts, sha, about)


def checksum(data_root: Path, folder: Path, names: list[str]) -> str:
    """Of names and contents; the same numbers as in experiments/PROTOCOL.md."""
    files = [p for n in names for p in (folder / f"{n}.json", folder / "text" / f"{n}.txt")]
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(data_root).as_posix()):
        digest.update(path.relative_to(data_root).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))  # git and zip change line ends
    return digest.hexdigest()[:16]
