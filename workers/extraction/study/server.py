"""LM Studio through its ``lms`` command: files, loading, unloading."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import requests

from .plan import CONTEXT, Model, ModelFile, StudyError

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
OFFLOADS = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5)  # share of the layers on the GPU
MARGIN_GB = 0.4
URL = "http://localhost:1234/v1"
HOME = Path.home() / ".lmstudio"


class LmStudio:
    def __init__(self) -> None:
        exe = shutil.which("lms") or next(
            (str(p) for n in ("lms.exe", "lms") if (p := HOME / "bin" / n).exists()), None
        )
        if exe is None:
            raise StudyError(
                "Nie ma LM Studio (polecenia lms). Zainstaluj je z https://lmstudio.ai"
            )
        self._exe = exe

    def run(self, *args: str, timeout: float = 600) -> str:
        env = {**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0"}
        try:
            out = subprocess.run(
                [self._exe, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise StudyError(f"lms {args[0]} nie odpowiada od {timeout:.0f} s") from exc
        text = ANSI.sub("", out.stdout + out.stderr)
        if out.returncode:
            raise StudyError(f"lms {' '.join(args)}: {text.strip()[:500]}")
        return text

    def start(self) -> None:
        if not self.alive():
            self.run("server", "start")
            for _ in range(30):
                if self.alive():
                    return
                time.sleep(1)
            raise StudyError("Serwer LM Studio nie wystartował na porcie 1234")

    @staticmethod
    def alive() -> bool:
        try:
            return requests.get(f"{URL}/models", timeout=10).ok
        except requests.RequestException:
            return False

    def unload(self) -> None:
        self.run("unload", "--all", timeout=120)

    def load(self, model: Model, offload: float) -> None:
        self.unload()
        self.run("load", *self._arguments(model, offload), "--identifier", identifier(model), "-y")

    def needed_gb(self, model: Model, offload: float) -> float:
        out = self.run("load", *self._arguments(model, offload), "--estimate-only", "-y")
        match = re.search(r"GPU Memory:\s*([\d.,]+)\s*(GB|GiB|MB|MiB)", out)
        if not match:
            raise StudyError(f"LM Studio nie podało, ile pamięci potrzebuje {model.label}")
        value = float(match[1].replace(",", "."))
        return value if match[2].startswith("G") else value / 1024

    def offload(self, model: Model, free_gb: float) -> float:
        """The most layers on the GPU that fit with a margin."""
        for share in OFFLOADS:
            need = self.needed_gb(model, share)
            if need + MARGIN_GB <= free_gb:
                return share
        raise StudyError(
            f"{model.label}: za mało wolnej pamięci karty ({free_gb:.1f} GB). "
            "Zamknij programy, które jej używają (gry, przeglądarka)."
        )

    @staticmethod
    def _arguments(model: Model, offload: float) -> list[str]:
        gpu = "max" if offload == 1 else str(offload)
        return [model.file.path, "-c", str(CONTEXT), "--gpu", gpu, "--parallel", "1"]

    def engine(self) -> str | None:
        """The selected llama.cpp build."""
        for line in self.run("runtime", "ls").splitlines():
            if "✓" in line:
                return line.split()[0]
        return None


def identifier(model: Model) -> str:
    return f"study-{model.key}"


def models_directory() -> Path:
    try:
        settings = json.loads((HOME / "settings.json").read_text(encoding="utf-8"))
        return Path(settings["downloadsFolder"])
    except (OSError, ValueError, KeyError):
        return HOME / "models"


def ensure_file(file: ModelFile, *, download: bool) -> None:
    """The exact model file of the study in LM Studio's folder; ``download`` fetches it."""
    target = models_directory() / file.path
    mark = target.with_name(target.name + ".study-sha256")
    if target.exists():
        stamp = f"{file.sha256} {target.stat().st_size} {int(target.stat().st_mtime)}"
        if mark.exists() and mark.read_text(encoding="utf-8") == stamp:
            return
        print(f"Sprawdzam sumę kontrolną {file.name} ...")
        if _sha256(target) != file.sha256:
            raise StudyError(f"{target} to inny plik niż w badaniu; usuń go i pobierz ponownie")
        mark.write_text(stamp, encoding="utf-8")
        return
    if not download:
        raise StudyError(f"Brak modelu {file.name}. Pobierz modele: study-models")
    _download(file, target)
    ensure_file(file, download=False)


def _download(file: ModelFile, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    done = part.stat().st_size if part.exists() else 0
    if shutil.disk_usage(target.parent).free < file.size - done + 2**30:
        raise StudyError(f"Za mało miejsca na dysku na {file.name} ({file.size / 1e9:.1f} GB)")
    if done < file.size:
        url = f"https://huggingface.co/{file.repo}/resolve/main/{file.name}"
        request = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
        # the certificates of the system: an antivirus that reads HTTPS puts its own there
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status != 206:
                done = 0
            with part.open("ab" if done else "wb") as out:
                while chunk := response.read(2**22):
                    out.write(chunk)
                    done += len(chunk)
                    print(f"\r{file.name}: {done / file.size:.0%}", end="", flush=True)
        print()
    if part.stat().st_size != file.size:
        raise StudyError(f"Pobieranie {file.name} się urwało; uruchom ponownie, a dokończę")
    part.replace(target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(2**22):
            digest.update(chunk)
    return digest.hexdigest()
