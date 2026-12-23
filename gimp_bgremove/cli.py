"""Batch-friendly background removal and GIMP inference worker."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .models import default_cache, registry


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Remove image backgrounds using local AI.")
    result.add_argument("--cache", type=Path, default=default_cache())
    result.add_argument("--manifests", type=Path, help="Directory of additional BiRefNet-compatible JSON model manifests")
    result.add_argument("--list-models", action="store_true")
    result.add_argument("--model", default="auto")
    result.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda", "directml", "coreml", "openvino", "rocm"])
    result.add_argument("--offline", action="store_true", help="Use already downloaded weights only")
    result.add_argument("--no-refine", action="store_true")
    result.add_argument("--decontaminate", action="store_true", help="Estimate foreground colors to reduce background spill")
    result.add_argument("--mask-only", action="store_true", help="Write a grayscale alpha mask PNG")
    result.add_argument("--raw-mask", action="store_true", help=argparse.SUPPRESS)
    result.add_argument("--output", "-o", type=Path, required=False, help="PNG file for one input or output directory for a batch")
    result.add_argument("inputs", type=Path, nargs="*")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.list_models:
        print(json.dumps([vars(model) for model in registry(args.manifests).values()], indent=2))
        return 0
    if not args.inputs or args.output is None:
        parser().error("provide one or more inputs and --output")
    os.environ.setdefault("NUMBA_CACHE_DIR", str(args.cache / "numba"))
    from PIL import Image, ImageOps
    from .engine import Engine, alpha_image, cutout

    try:
        engine = Engine(args.model, args.cache, args.device, args.offline, args.manifests,
                        progress=lambda message: print(message, file=sys.stderr, flush=True))
        multiple = len(args.inputs) > 1 or args.output.is_dir()
        if multiple:
            args.output.mkdir(parents=True, exist_ok=True)
        destinations = set()
        for source in args.inputs:
            suffix = ".mask" if args.raw_mask else ".png"
            destination = args.output / (source.stem + suffix) if multiple else args.output
            # A batch can contain same-named files from different folders.
            if destination.resolve() in destinations or destination.resolve() == source.resolve():
                raise ValueError(f"Input/output path collision: {destination}")
            destinations.add(destination.resolve())
            with Image.open(source) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGBA")
                matte = engine.predict(image, refine=not args.no_refine)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if args.raw_mask:
                    destination.write_bytes(alpha_image(matte).tobytes())
                else:
                    result = alpha_image(matte) if args.mask_only else cutout(image, matte, decontaminate=args.decontaminate)
                    result.save(destination, format="PNG")
            print(destination)
        return 0
    except Exception as error:
        print(f"Background removal failed: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
