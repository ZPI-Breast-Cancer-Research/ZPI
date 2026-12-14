"""``study-pack``: everything another computer needs to run the study, in one encrypted ZIP.

It holds the hospital reports, so it is always encrypted and is written outside the repository
or into its ignored ``data/`` folder.
"""

import json
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..evaluation.tracking import REPO_ROOT, git_state
from . import datasets
from .plan import StudyError

REPORT = Path("docs/extraction_report")
MODULE = Path("workers/extraction")
SKIP = shutil.ignore_patterns("__pycache__", "tests", "runs", "experiments", "Dockerfile")
NAME = "badanie-ekstrakcji"


def pack(data_root: Path, target: Path) -> str:
    """Writes ``target`` (.zip) and returns its password."""
    seven_zip = shutil.which("7z") or r"C:\Program Files\7-Zip\7z.exe"
    if not Path(seven_zip).exists():
        raise StudyError("Do szyfrowania potrzebny jest 7-Zip (https://www.7-zip.org)")
    target = target.resolve()
    if target.is_relative_to(REPO_ROOT) and not target.is_relative_to(REPO_ROOT / "data"):
        raise StudyError("Paczka zawiera opisy szpitalne; zapisz ją poza repozytorium")
    for name in datasets.SETS:
        datasets.load(name, data_root)  # the files are the ones of the protocol
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / NAME
        _collect(data_root, root)
        password = secrets.token_urlsafe(18)
        target.unlink(missing_ok=True)
        done = subprocess.run(
            [seven_zip, "a", "-tzip", "-mem=AES256", f"-p{password}", str(target), NAME],
            cwd=tmp,
            capture_output=True,
            text=True,
            errors="replace",
        )
    if done.returncode:
        raise StudyError(f"7-Zip: {done.stdout[-500:]}")
    return password


def _collect(data_root: Path, root: Path) -> None:
    shutil.copytree(REPO_ROOT / MODULE, root / MODULE, ignore=SKIP)
    shutil.copy(REPO_ROOT / "workers" / "__init__.py", root / "workers")
    version = root / MODULE / "VERSION.json"
    version.write_text(json.dumps(git_state()), encoding="utf-8")
    freeze = REPO_ROOT / MODULE / "experiments" / "FREEZE.json"
    if freeze.exists():
        (root / MODULE / "experiments").mkdir()
        shutil.copy(freeze, root / MODULE / "experiments")
    shutil.copytree(REPO_ROOT / REPORT, root / REPORT, ignore=shutil.ignore_patterns("paczka"))
    for path in (REPO_ROOT / REPORT / "paczka").iterdir():
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        # cmd.exe needs CRLF, sh needs LF
        (root / path.name).write_text(
            text, encoding="utf-8", newline="\r\n" if path.suffix == ".bat" else "\n"
        )
    data = root / "data"
    data.mkdir()
    shutil.copy(data_root / datasets.SPLIT_FILE, data)
    for folder, plan_dir, _ in {v[0]: v for v in datasets.SETS.values()}.values():
        (data / folder / "text").mkdir(parents=True)
        for pattern in ("*.json", "text/*.txt"):
            for path in (data_root / folder).glob(pattern):
                shutil.copy(path, data / path.relative_to(data_root))
        if plan_dir:
            # only what the report needs, without the facts of the scenarios
            plan = json.loads((data_root / plan_dir / "plan.json").read_text(encoding="utf-8"))
            kept = [
                {k: s[k] for k in ("id", "style", "author", "category")} for s in plan["scenarios"]
            ]
            (data / plan_dir / "plan.json").write_text(
                json.dumps({"scenarios": kept}, ensure_ascii=False), encoding="utf-8"
            )
