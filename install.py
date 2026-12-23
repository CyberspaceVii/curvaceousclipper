#!/usr/bin/env python3
"""Install the GIMP front-end and an isolated inference environment."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
NAME = "gimp-background-remover"


def gimp_directory():
    override = os.environ.get("GIMP3_DIRECTORY") or os.environ.get("GIMP_DIRECTORY")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ["APPDATA"]) / "GIMP"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "GIMP"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "GIMP"
    versions = [path for path in base.glob("3.*") if path.is_dir() and all(p.isdigit() for p in path.name.split("."))]
    return max(versions, key=lambda p: tuple(map(int, p.name.split("."))), default=base / "3.0")


def default_environment():
    if sys.platform == "win32":
        base = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / NAME / "venv"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gimp-dir", type=Path, default=gimp_directory())
    parser.add_argument("--venv", type=Path, default=default_environment())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--manifests", type=Path)
    parser.add_argument("--runtime", default="cpu", choices=["cpu", "cuda", "directml", "openvino"])
    parser.add_argument("--use-current-python", action="store_true", help="Use an existing Python environment with the required dependencies")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or newer is required. Python 3.12 or 3.13 is recommended.")
    if args.use_current_python:
        python = Path(sys.executable)
    else:
        environment = args.venv.expanduser().resolve()
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        runtime = {"cpu": "onnxruntime", "cuda": "onnxruntime-gpu", "directml": "onnxruntime-directml", "openvino": "onnxruntime-openvino"}[args.runtime]
        print("Installing the local AI runtime. This may take a few minutes.", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--only-binary=:all:",
                        "numpy>=1.26", "Pillow>=10", "scipy>=1.11", f"{runtime}>=1.20"], check=True)
    subprocess.run([str(python), "-c", "import numpy, PIL, scipy, onnxruntime; print(onnxruntime.get_available_providers())"], check=True)
    destination = args.gimp_dir.expanduser().resolve() / "plug-ins" / NAME
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / f"{NAME}.py", destination)
    (destination / f"{NAME}.py").chmod(0o755)
    module_dir = destination / "gimp_bgremove"
    module_dir.mkdir(exist_ok=True)
    for filename in ("__init__.py", "brush.py", "cli.py", "editor.py", "engine.py", "models.py"):
        shutil.copy2(ROOT / "gimp_bgremove" / filename, module_dir)
    shutil.copy2(ROOT / "LICENSE", destination)
    if (ROOT / "locale").is_dir():
        shutil.copytree(ROOT / "locale", destination / "locale", dirs_exist_ok=True)
    config = {"python": str(python)}
    if args.cache:
        config["cache"] = str(args.cache.expanduser().resolve())
    if args.manifests:
        config["manifests"] = str(args.manifests.expanduser().resolve())
    (destination / "worker.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"Installed: {destination}\nRestart GIMP and open Filters → c7 → Curvaceous Clipper → Remove Background or Subject.")


if __name__ == "__main__":
    main()
