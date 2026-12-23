#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""GIMP 3 entry points for background removal and mask refinement."""

from __future__ import annotations

import gettext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gegl, Gimp, GimpUi, GLib, GObject, Gtk

PLUGIN_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PLUGIN_DIR))

from gimp_bgremove.models import registry

_ = gettext.translation("gimp-background-remover", localedir=PLUGIN_DIR / "locale", fallback=True).gettext
REMOVE = "plug-in-ai-background-remover"
REFINE = "plug-in-ai-background-refine-mask"


def worker_settings():
    path = PLUGIN_DIR / "worker.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"python": sys.executable}


def worker_environment():
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PYTHONUTF8"] = "1"
    return env


def drawable_bytes(drawable, format_name):
    buffer = drawable.get_buffer()
    rect = buffer.get_extent()
    return bytes(buffer.get(rect, 1.0, format_name, Gegl.AbyssPolicy.NONE))


def existing_mask(layer):
    mask = layer.get_mask()
    return drawable_bytes(mask, "Y u8") if mask is not None else None


def apply_mask(image, layer, alpha):
    width, height = layer.get_width(), layer.get_height()
    if len(alpha) != width * height:
        raise ValueError(_("The returned mask dimensions do not match the selected layer."))
    image.undo_group_start()
    saved_selection = None
    try:
        if not Gimp.Selection.is_empty(image):
            saved_selection = Gimp.Selection.save(image)
            Gimp.Selection.none(image)
        mask = layer.get_mask()
        if mask is None:
            mask = layer.create_mask(Gimp.AddMaskType.WHITE)
            if not layer.add_mask(mask):
                raise RuntimeError(_("GIMP could not attach the layer mask."))
        # The shadow buffer makes pixel changes undoable, including on an existing mask.
        buffer = mask.get_shadow_buffer()
        rect = buffer.get_extent()
        buffer.set(rect, "Y u8", alpha)
        buffer.flush()
        if not mask.merge_shadow(True):
            raise RuntimeError(_("GIMP could not update the layer mask."))
        mask.update(0, 0, width, height)
        layer.set_apply_mask(True)
        layer.set_edit_mask(True)
        layer.set_show_mask(False)
        layer.update(0, 0, width, height)
    finally:
        if saved_selection is not None:
            image.select_item(Gimp.ChannelOps.REPLACE, saved_selection)
            image.remove_channel(saved_selection)
        image.undo_group_end()
    Gimp.displays_flush()


def save_preview(path, width, height, rgba):
    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB,
                                             True, 8, width, height, width * 4)
    pixbuf.savev(str(path), "png", [], [])


class UserCancelled(Exception):
    pass


def worker_mask(width, height, rgba, config, interactive):
    settings = worker_settings()
    with tempfile.TemporaryDirectory(prefix="gimp-background-remover-") as directory:
        directory = Path(directory)
        source = directory / "source.png"
        output = directory / "alpha.mask"
        log = directory / "worker.log"
        save_preview(source, width, height, rgba)
        command = [settings["python"], "-m", "gimp_bgremove.cli", "--raw-mask",
                   "--model", config.get_property("model"), "--device", config.get_property("device"),
                   "--output", str(output), str(source)]
        if settings.get("cache"):
            command += ["--cache", settings["cache"]]
        if settings.get("manifests"):
            command += ["--manifests", settings["manifests"]]
        if not config.get_property("refine-edges"):
            command.append("--no-refine")
        if config.get_property("offline"):
            command.append("--offline")
        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=PLUGIN_DIR, env=worker_environment(), stdout=stream, stderr=stream,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                if interactive:
                    wait_for_worker(process, log, config.get_property("invert"))
                else:
                    process.wait()
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        if process.returncode or not output.is_file():
            raise RuntimeError(log.read_text(encoding="utf-8", errors="replace")[-3000:])
        result = output.read_bytes()
        if len(result) != width * height:
            raise RuntimeError(_("The inference worker returned an invalid mask."))
        return result


def wait_for_worker(process, log, invert=False):
    title = _("Curvaceous Clipper — Removing Subject") if invert else _("Curvaceous Clipper — Removing Background")
    dialog = Gtk.Dialog(title=title, modal=True)
    dialog.set_default_size(440, 120)
    dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    content = dialog.get_content_area()
    content.set_border_width(16)
    content.set_spacing(12)
    label = Gtk.Label(label=_("Preparing image…"), xalign=0)
    label.set_line_wrap(True)
    progress = Gtk.ProgressBar()
    content.pack_start(label, False, False, 0)
    content.pack_start(progress, False, False, 0)

    def poll():
        progress.pulse()
        if log.exists():
            lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            if lines and process.poll() is None:
                label.set_text(lines[-1][:240])
        if process.poll() is not None:
            dialog.response(Gtk.ResponseType.OK)
        return True

    timer = GLib.timeout_add(150, poll)
    dialog.show_all()
    try:
        if dialog.run() != Gtk.ResponseType.OK:
            raise UserCancelled()
    finally:
        GLib.source_remove(timer)
        dialog.destroy()


def options_dialog(config):
    dialog = Gtk.Dialog(title=_("Curvaceous Clipper — Remove Background"), modal=True)
    dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    remove_button = dialog.add_button(_("Remove Background"), Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    content = dialog.get_content_area()
    content.set_border_width(16)
    content.set_spacing(14)
    dialog.set_default_size(440, -1)
    grid = Gtk.Grid(column_spacing=12, row_spacing=8)
    content.pack_start(grid, False, False, 0)
    target = Gtk.ComboBoxText()
    target.append("background", _("Background"))
    target.append("subject", _("Subject"))
    target.set_active_id("subject" if config.get_property("invert") else "background")
    target.set_hexpand(True)
    target.get_accessible().set_name(_("Remove"))
    grid.attach(Gtk.Label(label=_("Remove"), xalign=0), 0, 0, 1, 1)
    grid.attach(target, 1, 0, 1, 1)

    def update_target(*args):
        if target.get_active_id() == "subject":
            dialog.set_title(_("Curvaceous Clipper — Remove Subject"))
            remove_button.set_label(_("Remove Subject"))
        else:
            dialog.set_title(_("Curvaceous Clipper — Remove Background"))
            remove_button.set_label(_("Remove Background"))

    target.connect("changed", update_target)
    update_target()
    settings = worker_settings()
    manifests = Path(settings["manifests"]) if settings.get("manifests") else None
    model = Gtk.ComboBoxText()
    model.append("auto", _("Automatic (recommended)"))
    labels = {
        "birefnet-lite": _("Fast"),
        "birefnet-matting": _("Detailed edges"),
        "birefnet-hr-matting": _("High resolution"),
    }
    for item in registry(manifests).values():
        model.append(item.name, labels.get(item.name, item.title))
    model.set_active_id(config.get_property("model"))
    if model.get_active() < 0:
        model.set_active(0)
    model.set_hexpand(True)
    model.get_accessible().set_name(_("Quality"))
    grid.attach(Gtk.Label(label=_("Quality"), xalign=0), 0, 1, 1, 1)
    grid.attach(model, 1, 1, 1, 1)
    descriptions = {
        "auto": _("Balances speed and detail for your device."),
        "birefnet-lite": _("A quick first pass for most images."),
        "birefnet-matting": _("More detail around hair, fur and soft edges."),
        "birefnet-hr-matting": _("Uses more time and memory for high-resolution detail."),
    }
    description = Gtk.Label(xalign=0, wrap=True, max_width_chars=42)

    def update_description(*args):
        description.set_text(descriptions.get(model.get_active_id(), _("Use the selected custom model.")))

    model.connect("changed", update_description)
    update_description()
    grid.attach(description, 1, 2, 1, 1)

    advanced = Gtk.Expander(label=_("Advanced settings"))
    advanced_grid = Gtk.Grid(column_spacing=12, row_spacing=8, margin_top=8)
    advanced.add(advanced_grid)
    content.pack_start(advanced, False, False, 0)
    device = Gtk.ComboBoxText()
    device.append("auto", _("Automatic (recommended)"))
    device.append("cpu", _("CPU (processor)"))
    try:
        available = json.loads(subprocess.check_output(
            [settings["python"], "-c", "import json, onnxruntime; print(json.dumps(onnxruntime.get_available_providers()))"],
            env=worker_environment(), timeout=5, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), text=True))
    except (OSError, subprocess.SubprocessError, ValueError):
        available = []
    for identifier, title, provider in [
        ("cuda", _("NVIDIA graphics (CUDA)"), "CUDAExecutionProvider"),
        ("directml", _("Graphics (DirectML)"), "DmlExecutionProvider"),
        ("coreml", _("Apple acceleration (Core ML)"), "CoreMLExecutionProvider"),
        ("openvino", _("Intel acceleration (OpenVINO)"), "OpenVINOExecutionProvider"),
        ("rocm", _("AMD graphics (ROCm)"), "ROCMExecutionProvider"),
    ]:
        if provider in available:
            device.append(identifier, title)
    device.set_active_id(config.get_property("device"))
    if device.get_active() < 0:
        device.set_active(0)
    device.set_hexpand(True)
    device.get_accessible().set_name(_("Processing device"))
    advanced_grid.attach(Gtk.Label(label=_("Processing device"), xalign=0), 0, 0, 1, 1)
    advanced_grid.attach(device, 1, 0, 1, 1)
    checks = {}
    for row, (name, label) in enumerate([
        ("refine-edges", _("Improve fine edges")),
        ("interactive-edit", _("Review the mask before applying")),
        ("offline", _("Use downloaded models only")),
    ], start=1):
        check = Gtk.CheckButton(label=label)
        check.set_active(config.get_property(name))
        advanced_grid.attach(check, 0, row, 2, 1)
        checks[name] = check
    notice = Gtk.Label(xalign=0, wrap=True, max_width_chars=58)

    def update_notice(*args):
        if checks["offline"].get_active():
            notice.set_text(_("Images stay on this device. Only downloaded models are used."))
        else:
            notice.set_text(_("Images stay on this device. Models are downloaded when needed."))

    checks["offline"].connect("toggled", update_notice)
    update_notice()
    content.pack_start(notice, False, False, 0)
    dialog.show_all()
    try:
        if dialog.run() != Gtk.ResponseType.OK:
            raise UserCancelled()
        config.set_property("invert", target.get_active_id() == "subject")
        config.set_property("model", model.get_active_id())
        config.set_property("device", device.get_active_id())
        for name, widget in checks.items():
            config.set_property(name, widget.get_active())
    finally:
        dialog.destroy()


def edit_mask(width, height, rgba, alpha):
    from gimp_bgremove.editor import MaskEditor
    dialog = MaskEditor(width, height, rgba, alpha)
    try:
        if dialog.run() != Gtk.ResponseType.OK:
            raise UserCancelled()
        return dialog.document.alpha()
    finally:
        dialog.destroy()


def run(procedure, run_mode, image, drawables, config, _data):
    try:
        if len(drawables) != 1:
            return procedure.new_return_values(Gimp.PDBStatusType.CALLING_ERROR, GLib.Error(_("Select one image layer.")))
        selected = drawables[0]
        layer = Gimp.Layer.from_mask(selected) if isinstance(selected, Gimp.LayerMask) else selected
        if not isinstance(layer, Gimp.Layer):
            return procedure.new_return_values(Gimp.PDBStatusType.CALLING_ERROR, GLib.Error(_("Select one image layer.")))
        if layer.is_group():
            return procedure.new_return_values(Gimp.PDBStatusType.CALLING_ERROR, GLib.Error(_("Select a pixel layer instead of a group.")))
        interactive = run_mode == Gimp.RunMode.INTERACTIVE
        if interactive:
            GimpUi.init("gimp-background-remover")
        width, height = layer.get_width(), layer.get_height()
        rgba = drawable_bytes(layer, "R'G'B'A u8")
        prior = existing_mask(layer)
        if procedure.get_name() == REFINE:
            if prior is None:
                raise ValueError(_("This layer doesn't have a mask. Run Curvaceous Clipper's Remove Background action first."))
            if not interactive:
                raise ValueError(_("Mask refinement requires interactive mode."))
            alpha = edit_mask(width, height, rgba, prior)
        else:
            if interactive:
                options_dialog(config)
            alpha = worker_mask(width, height, rgba, config, interactive)
            if config.get_property("invert"):
                alpha = alpha.translate(bytes(range(255, -1, -1)))
            if prior is not None:
                # Combine with the existing mask to retain its hidden regions.
                # The review dialog can explicitly restore any of those regions.
                alpha = bytes((a * b + 127) // 255 for a, b in zip(alpha, prior))
            if interactive and config.get_property("interactive-edit"):
                alpha = edit_mask(width, height, rgba, alpha)
        apply_mask(image, layer, alpha)
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, None)
    except UserCancelled:
        return procedure.new_return_values(Gimp.PDBStatusType.CANCEL, None)
    except Exception as error:
        return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(str(error)))


class BackgroundRemover(Gimp.PlugIn):
    def do_set_i18n(self, _name):
        return False, None, None

    def do_query_procedures(self):
        return [REMOVE, REFINE]

    def do_create_procedure(self, name):
        procedure = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, run, None)
        procedure.set_image_types("RGB*, GRAY*")
        procedure.set_sensitivity_mask(Gimp.ProcedureSensitivityMask.DRAWABLE)
        procedure.set_attribution("cyberspace7.org", "GPL-3.0-or-later", "2026")
        if name == REMOVE:
            procedure.set_menu_label(_("Remove Background or Subject…"))
            procedure.set_documentation(_("Remove an image background or subject and create an editable layer mask."),
                                        _("Run a local segmentation model, optionally refine the alpha and review with brushes."), name)
            flags = GObject.ParamFlags.READWRITE
            procedure.add_string_argument("model", _("Model"), _("Model ID or auto"), "auto", flags)
            procedure.add_string_argument("device", _("Device"), _("Inference device"), "auto", flags)
            procedure.add_boolean_argument("refine-edges", _("Refine edges"), _("Use full-resolution guided filtering"), True, flags)
            procedure.add_boolean_argument("interactive-edit", _("Review mask"), _("Open brush editor before applying"), True, flags)
            procedure.add_boolean_argument("offline", _("Offline"), _("Require cached model weights"), False, flags)
            procedure.add_boolean_argument("invert", _("Remove subject"), _("Keep the background instead of the subject"), False, flags)
        else:
            procedure.set_menu_label(_("Refine Mask…"))
            procedure.set_documentation(_("Refine the selected layer's existing alpha mask."),
                                        _("Restore or erase mask pixels interactively."), name)
        procedure.add_menu_path("<Image>/Filters/c7/Curvaceous Clipper")
        return procedure


Gimp.main(BackgroundRemover.__gtype__, sys.argv)
