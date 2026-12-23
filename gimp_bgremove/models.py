"""Versioned ONNX model registry and verified, atomic model downloads."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
import re
import tempfile
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Model:
    name: str
    title: str
    url: str
    sha256: str
    resolution: int
    license: str
    source: str

    @property
    def filename(self) -> str:
        return f"{self.name}-{self.sha256[:12]}.onnx"


MODELS = {
    model.name: model for model in (
        Model(
            "birefnet-lite", "BiRefNet Lite (fast)",
            "https://huggingface.co/onnx-community/BiRefNet_lite-ONNX/resolve/f82954f197e4671c1934c01d7dd85b9687c011b9/onnx/model.onnx",
            "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
            1024, "MIT", "https://huggingface.co/ZhengPeng7/BiRefNet_lite",
        ),
        Model(
            "birefnet-matting", "BiRefNet Matting (quality)",
            "https://huggingface.co/emrikol/birefnet-matting-onnx/resolve/adaeb8d928a7486b6143201180c4d9dcb1a4f48d/birefnet-matting.onnx",
            "f0843e38f6a4e88efc8c5fad4178ad7ed6c818346ce12f82e7b579324fe7e0c5",
            1024, "MIT", "https://huggingface.co/ZhengPeng7/BiRefNet-matting",
        ),
        Model(
            "birefnet-hr-matting", "BiRefNet HR Matting (high resolution)",
            "https://github.com/ZhengPeng7/BiRefNet/releases/download/v1/BiRefNet_HR-matting-epoch_135.onnx",
            "45b7d92ce0e2e75e1c8a564a9e84c87ac9da7f4315d2deeef3674864e809aef3",
            2048, "MIT", "https://huggingface.co/ZhengPeng7/BiRefNet_HR-matting",
        ),
    )
}


def registry(manifest_dir: Path | None = None) -> dict[str, Model]:
    """Load optional compatible model manifests from a directory."""
    models = MODELS.copy()
    if manifest_dir is None or not manifest_dir.is_dir():
        return models
    for manifest in sorted(manifest_dir.glob("*.json")):
        model = Model(**json.loads(manifest.read_text(encoding="utf-8")))
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", model.name):
            raise ValueError(f"Invalid model name in {manifest}")
        if not re.fullmatch(r"[a-f0-9]{64}", model.sha256):
            raise ValueError(f"Invalid SHA256 in {manifest}")
        if not model.url.startswith("https://") or model.resolution < 32:
            raise ValueError(f"Invalid URL or input resolution in {manifest}")
        if model.name in models:
            raise ValueError(f"Model already registered: {model.name}")
        models[model.name] = model
    return models


def default_cache() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "gimp-background-remover" / "models"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_model(model: Model, cache: Path, *, offline: bool = False, progress=print) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / model.filename
    if destination.is_file() and sha256(destination) == model.sha256:
        return destination
    if offline:
        raise FileNotFoundError(f"The {model.title} model is missing or could not be verified. Allow model downloads or choose a downloaded model.")
    progress(f"Downloading {model.title} (first use)…")
    # A unique temporary file prevents an interrupted or overlapping process from
    # leaving a partially downloaded model at the final path.
    with tempfile.NamedTemporaryFile(dir=cache, prefix=f"{model.name}-", suffix=".part", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            digest = hashlib.sha256()
            request = Request(model.url, headers={"User-Agent": "GIMP-Background-Remover/0.1"})
            with urlopen(request, timeout=60) as response:
                total = int(response.headers.get("Content-Length", "0"))
                downloaded = 0
                last_report = -10
                while block := response.read(1024 * 1024):
                    stream.write(block)
                    digest.update(block)
                    downloaded += len(block)
                    if total:
                        percentage = int(100 * downloaded / total)
                        if percentage >= last_report + 10:
                            progress(f"Downloading model: {percentage}%")
                            last_report = percentage
                    elif downloaded // (16 * 1024 * 1024) > last_report:
                        progress(f"Downloading model: {downloaded // (1024 * 1024)} MB")
                        last_report = downloaded // (16 * 1024 * 1024)
            if digest.hexdigest() != model.sha256:
                raise ValueError(f"SHA256 mismatch for {model.title}")
            stream.close()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    return destination
