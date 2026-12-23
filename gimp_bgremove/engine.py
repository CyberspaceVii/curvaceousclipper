"""ONNX inference and native-resolution alpha matte refinement."""
from __future__ import annotations

from pathlib import Path
import os

import numpy as np
from PIL import Image

from .models import Model, download_model, registry


def providers(device: str) -> list[str]:
    import onnxruntime as ort
    available = ort.get_available_providers()
    preferred = {
        "cuda": "CUDAExecutionProvider",
        "directml": "DmlExecutionProvider",
        "coreml": "CoreMLExecutionProvider",
        "openvino": "OpenVINOExecutionProvider",
        "rocm": "ROCMExecutionProvider",
    }
    if device == "cpu":
        return ["CPUExecutionProvider"]
    if device == "auto":
        for provider in preferred.values():
            if provider in available:
                return [provider, "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]
    provider = preferred.get(device)
    if provider not in available:
        raise ValueError(f"{device} is unavailable. ONNX Runtime providers: {', '.join(available)}")
    return [provider, "CPUExecutionProvider"]


def resize_float(image: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    return np.asarray(Image.fromarray(image.astype(np.float32)).resize(size, Image.Resampling.BILINEAR), dtype=np.float32)


def guided_refine(rgb: np.ndarray, matte: np.ndarray, radius: int = 6) -> np.ndarray:
    """Refine opacity near boundaries with a full-resolution guided filter.

    Keep confidently foreground/background regions intact, and retain soft
    opacity near transitions. No binary threshold is applied to the result.
    """
    from scipy.ndimage import uniform_filter, maximum_filter, minimum_filter

    if radius <= 0:
        return matte
    guide = np.asarray(Image.fromarray(rgb).convert("L"), dtype=np.float32) / 255
    size = 2 * radius + 1
    mean_i = uniform_filter(guide, size)
    mean_p = uniform_filter(matte, size)
    variance = uniform_filter(guide * guide, size) - mean_i * mean_i
    covariance = uniform_filter(guide * matte, size) - mean_i * mean_p
    a = covariance / (np.maximum(variance, 0) + 0.001)
    b = mean_p - a * mean_i
    result = uniform_filter(a, size) * guide + uniform_filter(b, size)
    boundary = (maximum_filter(matte, size) - minimum_filter(matte, size)) > 0.08
    return np.clip(np.where(boundary, result, matte), 0, 1)


class Engine:
    def __init__(self, model: str, cache: Path, device: str = "auto", offline: bool = False,
                 manifest_dir: Path | None = None, progress=print):
        import onnxruntime as ort

        self.providers = providers(device)
        models = registry(manifest_dir)
        if model == "auto":
            model = "birefnet-matting" if self.providers[0] != "CPUExecutionProvider" else "birefnet-lite"
        if model not in models:
            raise ValueError(f"Unknown model {model!r}; choose from {', '.join(models)}")
        self.model: Model = models[model]
        self.progress = progress
        path = download_model(self.model, cache, offline=offline, progress=progress)
        progress("Loading the background removal model…")
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(os.cpu_count() or 1, 6)
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if self.providers[0] == "DmlExecutionProvider":
            options.enable_mem_pattern = False
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=self.providers)

    def predict(self, image: Image.Image, refine: bool = True) -> np.ndarray:
        rgb = np.asarray(image.convert("RGB"))
        input_info = self.session.get_inputs()[0]
        shape = input_info.shape
        height = shape[2] if isinstance(shape[2], int) else self.model.resolution
        width = shape[3] if isinstance(shape[3], int) else self.model.resolution
        resized = image.convert("RGB").resize((width, height), Image.Resampling.BILINEAR)
        tensor = np.asarray(resized, dtype=np.float32) / 255.0
        tensor = (tensor - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array([0.229, 0.224, 0.225], dtype=np.float32)
        tensor = np.ascontiguousarray(tensor.transpose(2, 0, 1)[None])
        self.progress("Identifying the subject and background…")
        output = self.session.run(None, {input_info.name: tensor})[0].squeeze()
        if output.ndim != 2:
            raise ValueError(f"Unexpected output shape: {output.shape}")
        if not np.isfinite(output).all():
            raise ValueError("The model returned invalid alpha values")
        # BiRefNet's ONNX exports return logits. Preserve absolute confidence.
        matte = 1.0 / (1.0 + np.exp(-np.clip(output, -40, 40)))
        matte = resize_float(matte, image.size)
        if refine:
            self.progress("Refining fine edges…")
            matte = guided_refine(rgb, matte)
        return np.clip(matte, 0, 1)


def alpha_image(matte: np.ndarray) -> Image.Image:
    return Image.fromarray(np.round(np.clip(matte, 0, 1) * 255).astype(np.uint8))


def cutout(image: Image.Image, matte: np.ndarray, *, decontaminate: bool = False) -> Image.Image:
    rgba = image.convert("RGBA")
    if decontaminate:
        from pymatting import estimate_foreground_ml
        pixels = np.asarray(rgba.convert("RGB"), dtype=np.float64) / 255.0
        foreground = estimate_foreground_ml(pixels, matte.astype(np.float64))
        rgba = Image.fromarray(np.round(np.clip(foreground, 0, 1) * 255).astype(np.uint8)).convert("RGBA")
    original_alpha = np.asarray(image.convert("RGBA").getchannel("A"), dtype=np.float32) / 255.0
    rgba.putalpha(alpha_image(matte * original_alpha))
    return rgba
