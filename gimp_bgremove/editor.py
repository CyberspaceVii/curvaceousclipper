"""GTK mask refinement dialog for the GIMP plug-in."""
from __future__ import annotations

import math
import gettext
from pathlib import Path
import cairo
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .brush import MaskDocument

_ = gettext.translation("gimp-background-remover", localedir=Path(__file__).resolve().parents[1] / "locale", fallback=True).gettext


class MaskEditor(Gtk.Dialog):
    def __init__(self, width: int, height: int, rgba: bytes, mask: bytes):
        super().__init__(title=_("Curvaceous Clipper — Refine Mask"))
        self.set_default_size(1020, 740)
        self.set_size_request(660, 440)
        self.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        self.add_button(_("Apply Mask"), Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.document = MaskDocument(width, height, mask, rgba)
        self.source = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB,
                                                     True, 8, width, height, width * 4)
        self.zoom = min(640 / width, 540 / height, 1.0)
        self.fit_to_window = True
        self.zoom_idle = None
        self.last_point = None
        self.cursor = None
        self.pan_origin = None
        root = self.get_content_area()
        root.set_spacing(8)
        root.set_border_width(12)
        workspace = Gtk.Box(spacing=12)
        root.pack_start(workspace, True, True, 0)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.set_size_request(208, -1)
        sidebar.set_hexpand(False)
        workspace.pack_start(sidebar, False, False, 0)
        self.brush_controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        sidebar.pack_start(self.brush_controls, False, False, 0)
        self.brush_controls.pack_start(Gtk.Label(label=_("Brush"), xalign=0), False, False, 0)

        tools = Gtk.Box()
        tools.get_style_context().add_class("linked")
        self.restore_button = Gtk.RadioButton.new_with_label(None, _("Restore"))
        self.erase_button = Gtk.RadioButton.new_with_label_from_widget(self.restore_button, _("Erase"))
        for button in (self.restore_button, self.erase_button):
            button.set_mode(False)
            tools.pack_start(button, True, True, 0)
        self.restore_button.set_tooltip_text(_("Bring back removed areas (R)"))
        self.erase_button.set_tooltip_text(_("Remove unwanted areas (E)"))
        self.brush_controls.pack_start(tools, False, False, 0)

        self.size = self.slider(self.brush_controls, _("Size"), 1, 512, 36, _("px"))
        self.hardness = self.slider(self.brush_controls, _("Hardness"), 0, 100, 80, "%")
        self.opacity = self.slider(self.brush_controls, _("Opacity"), 1, 100, 100, "%")
        self.follow_edges = Gtk.CheckButton(label=_("Follow color edges"))
        self.follow_edges.set_tooltip_text(_("Limits the brush to colors similar to those under its center."))
        self.brush_controls.pack_start(self.follow_edges, False, False, 0)
        self.sensitivity = self.slider(self.brush_controls, _("Edge sensitivity"), 0, 100, 60, "%")
        self.sensitivity.set_tooltip_text(_("Higher values restrict painting to more similar colors."))
        self.sensitivity.get_parent().set_sensitive(False)
        self.follow_edges.connect("toggled", lambda button: self.sensitivity.get_parent().set_sensitive(button.get_active()))

        sidebar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        history = Gtk.Box(spacing=6)
        sidebar.pack_start(history, False, False, 0)
        self.undo_button = self.button(history, _("Undo"), self.undo, expand=True)
        self.redo_button = self.button(history, _("Redo"), self.redo, expand=True)
        self.undo_button.set_tooltip_text(_("Undo the last edit (Ctrl+Z)"))
        self.redo_button.set_tooltip_text(_("Redo the last edit (Ctrl+Shift+Z)"))
        self.invert_button = Gtk.Button(label=_("Invert mask"))
        self.invert_button.set_tooltip_text(_("Swap visible and hidden areas of the mask."))
        self.invert_button.connect("clicked", self.invert)
        sidebar.pack_start(self.invert_button, False, False, 0)
        self.reset_button = Gtk.Button(label=_("Reset edits"))
        self.reset_button.set_tooltip_text(_("Restore the mask to its state when this editor opened."))
        self.reset_button.connect("clicked", self.reset)
        sidebar.pack_start(self.reset_button, False, False, 0)

        canvas = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        canvas.set_hexpand(True)
        workspace.pack_start(canvas, True, True, 0)
        toolbar = Gtk.Box(spacing=6)
        canvas.pack_start(toolbar, False, False, 0)
        preview_label = Gtk.Label(label=_("Preview"))
        self.preview = self.combo([("transparent", _("Transparent")), ("original", _("Original")),
                                   ("mask", _("Mask")), ("solid", _("Solid Color"))])
        self.preview.get_accessible().set_name(_("Preview"))
        self.background_color = Gtk.ColorButton()
        self.background_color.set_rgba(Gdk.RGBA(1, 1, 1, 1))
        self.background_color.set_title(_("Preview Background Color"))
        self.background_color.set_no_show_all(True)
        self.background_color.set_tooltip_text(_("Preview Background Color"))
        self.background_color.connect("color-set", lambda *_: self.area.queue_draw())
        toolbar.pack_start(preview_label, False, False, 0)
        toolbar.pack_start(self.preview, False, False, 0)
        toolbar.pack_start(self.background_color, False, False, 0)
        zoom_controls = Gtk.Box(spacing=4)
        toolbar.pack_end(zoom_controls, False, False, 0)
        self.button(zoom_controls, "−", lambda *_: self.change_zoom(0.8)).set_tooltip_text(_("Zoom out"))
        self.zoom_label = Gtk.Label(width_chars=5)
        zoom_controls.pack_start(self.zoom_label, False, False, 0)
        self.button(zoom_controls, "+", lambda *_: self.change_zoom(1.25)).set_tooltip_text(_("Zoom in"))
        self.button(zoom_controls, _("Fit"), self.fit).set_tooltip_text(_("Fit image to the available space"))
        self.button(zoom_controls, "1:1", lambda *_: self.change_zoom(1 / self.zoom)).set_tooltip_text(_("View actual pixels"))

        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.area = Gtk.DrawingArea()
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                             Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK |
                             Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.area.connect("draw", self.draw)
        self.area.connect("button-press-event", self.press)
        self.area.connect("motion-notify-event", self.motion)
        self.area.connect("button-release-event", self.release)
        self.area.connect("leave-notify-event", self.leave)
        self.area.connect("scroll-event", self.scroll)
        self.scroller.add(self.area)
        canvas.pack_start(self.scroller, True, True, 0)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        canvas.pack_start(self.status, False, False, 0)
        self.preview.connect("changed", self.preview_changed)
        self.restore_button.connect("toggled", self.update_status)
        self.size.connect("value-changed", lambda *_: self.area.queue_draw())
        self.scroller.connect("size-allocate", self.resize_canvas)
        self.connect("key-press-event", self.keypress)
        self.connect("destroy", self.cancel_pending_zoom)
        self.set_focus(self.restore_button)
        self.update_zoom()
        self.update_history()
        self.update_status()
        self.show_all()

    @staticmethod
    def combo(items):
        combo = Gtk.ComboBoxText()
        for key, label in items:
            combo.append(key, label)
        combo.set_active(0)
        return combo

    @staticmethod
    def button(box, text, callback, expand=False):
        button = Gtk.Button(label=text)
        button.connect("clicked", callback)
        box.pack_start(button, expand, expand, 0)
        return button

    @staticmethod
    def slider(container, label, minimum, maximum, value, unit):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.pack_start(Gtk.Label(label=label, xalign=0), False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, minimum, maximum, 1)
        scale.set_value(value)
        scale.set_digits(0)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.connect("format-value", lambda _scale, amount: f"{amount:.0f} {unit}")
        scale.set_hexpand(True)
        scale.set_size_request(130, -1)
        scale.get_accessible().set_name(label)
        box.pack_start(scale, True, True, 0)
        container.pack_start(box, False, False, 0)
        return scale

    def update_history(self):
        self.undo_button.set_sensitive(bool(self.document.undo_stack))
        self.redo_button.set_sensitive(bool(self.document.redo_stack))
        self.reset_button.set_sensitive(bool(self.document.undo_stack))
        self.area.queue_draw()

    def undo(self, *_):
        self.document.undo()
        self.update_history()

    def redo(self, *_):
        self.document.redo()
        self.update_history()

    def invert(self, *_):
        self.document.invert()
        self.update_history()
        if self.preview.get_active_id() == "original":
            self.preview.set_active_id("transparent")

    def reset(self, *_):
        self.document.reset()
        self.update_history()

    def keypress(self, _widget, event):
        key = Gdk.keyval_to_lower(event.keyval)
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if key == Gdk.KEY_z:
                self.redo() if event.state & Gdk.ModifierType.SHIFT_MASK else self.undo()
                return True
            if key == Gdk.KEY_y:
                self.redo()
                return True
        elif self.preview.get_active_id() != "original":
            if key == Gdk.KEY_r:
                self.restore_button.set_active(True)
                return True
            if key == Gdk.KEY_e:
                self.erase_button.set_active(True)
                return True
        return False

    def change_zoom(self, factor, point=None):
        self.cancel_pending_zoom()
        horizontal = self.scroller.get_hadjustment()
        vertical = self.scroller.get_vadjustment()
        x = horizontal.get_value()
        y = vertical.get_value()
        if point is None:
            point = (x + horizontal.get_page_size() / 2, y + vertical.get_page_size() / 2)
        ox, oy = self.origin()
        image_x, image_y = (point[0] - ox) / self.zoom, (point[1] - oy) / self.zoom
        view_x, view_y = point[0] - x, point[1] - y
        self.fit_to_window = False
        self.zoom = max(0.02, min(8.0, self.zoom * factor))
        self.update_zoom()

        def keep_position():
            self.zoom_idle = None
            ox, oy = self.origin()
            horizontal.set_value(ox + image_x * self.zoom - view_x)
            vertical.set_value(oy + image_y * self.zoom - view_y)
            return False

        self.zoom_idle = GLib.idle_add(keep_position)

    def cancel_pending_zoom(self, *args):
        if self.zoom_idle is not None:
            GLib.source_remove(self.zoom_idle)
            self.zoom_idle = None

    def fit(self, *_):
        self.cancel_pending_zoom()
        self.fit_to_window = True
        self.resize_canvas()

    def resize_canvas(self, *_):
        if self.fit_to_window:
            width = max(1, self.scroller.get_allocated_width() - 12)
            height = max(1, self.scroller.get_allocated_height() - 12)
            zoom = min(width / self.document.width, height / self.document.height, 1.0)
            if zoom > 0 and abs(self.zoom - zoom) > 0.001:
                self.zoom = zoom
                self.update_zoom()

    def update_zoom(self):
        self.zoom_label.set_text(f"{self.zoom * 100:.0f}%")
        self.area.set_size_request(math.ceil(self.document.width * self.zoom), math.ceil(self.document.height * self.zoom))
        self.area.queue_draw()

    def scroll(self, _widget, event):
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        if event.direction == Gdk.ScrollDirection.UP:
            self.change_zoom(1.25, (event.x, event.y))
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.change_zoom(0.8, (event.x, event.y))
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            success, _, dy = event.get_scroll_deltas()
            if success and dy:
                self.change_zoom(1.25 ** -dy, (event.x, event.y))
        return True

    def origin(self):
        return (max(0, (self.area.get_allocated_width() - self.document.width * self.zoom) / 2),
                max(0, (self.area.get_allocated_height() - self.document.height * self.zoom) / 2))

    def preview_changed(self, *_):
        mode = self.preview.get_active_id()
        self.background_color.set_visible(mode == "solid")
        self.brush_controls.set_sensitive(mode != "original")
        self.cursor = None
        self.update_status()
        self.area.queue_draw()

    def update_status(self, *args):
        if self.preview.get_active_id() == "original":
            message = _("Original image. Choose another preview to edit the mask.")
        elif self.restore_button.get_active():
            message = _("Paint over missing parts to restore them. Ctrl+scroll to zoom. Middle-drag to pan.")
        else:
            message = _("Paint over unwanted areas to remove them. Ctrl+scroll to zoom. Middle-drag to pan.")
        self.status.set_text(message)

    def draw(self, _widget, context):
        ox, oy = self.origin()
        w, h = self.document.width, self.document.height
        context.set_source_rgb(0.16, 0.16, 0.16)
        context.paint()
        context.save()
        context.rectangle(ox, oy, w * self.zoom, h * self.zoom)
        context.clip()
        preview = self.preview.get_active_id()
        if preview in ("transparent", "original"):
            block = 12
            x1, y1, x2, y2 = context.clip_extents()
            for yy in range(max(0, int((y1 - oy) // block)), math.ceil((y2 - oy) / block)):
                for xx in range(max(0, int((x1 - ox) // block)), math.ceil((x2 - ox) / block)):
                    shade = 0.67 if (xx + yy) % 2 else 0.84
                    context.set_source_rgb(shade, shade, shade)
                    context.rectangle(ox + xx * block, oy + yy * block, block, block)
                    context.fill()
        elif preview == "solid":
            color = self.background_color.get_rgba()
            context.set_source_rgb(color.red, color.green, color.blue)
            context.paint()
        else:
            context.set_source_rgb(0, 0, 0)
            context.paint()
        context.translate(ox, oy)
        context.scale(self.zoom, self.zoom)
        if preview == "mask":
            context.set_source_rgb(1, 1, 1)
            context.mask_surface(self.document.surface, 0, 0)
        else:
            Gdk.cairo_set_source_pixbuf(context, self.source, 0, 0)
            if preview == "original":
                context.paint()
            else:
                context.mask_surface(self.document.surface, 0, 0)
        if self.cursor is not None:
            context.arc(*self.cursor, self.size.get_value() / 2, 0, math.tau)
            context.set_line_width(2 / self.zoom)
            context.set_source_rgb(0, 0, 0)
            context.stroke_preserve()
            context.set_line_width(1 / self.zoom)
            context.set_source_rgb(1, 1, 1)
            context.stroke()
        context.restore()
        return False

    def position(self, event):
        ox, oy = self.origin()
        return ((event.x - ox) / self.zoom, (event.y - oy) / self.zoom)

    def brush_settings(self, event):
        restore = self.restore_button.get_active()
        pressure = 1.0
        device = event.get_source_device()
        if device is not None and device.get_source() in (Gdk.InputSource.PEN, Gdk.InputSource.ERASER):
            success, value = event.get_axis(Gdk.AxisUse.PRESSURE)
            if success:
                pressure = max(0.0, min(1.0, value))
            if device.get_source() == Gdk.InputSource.ERASER:
                restore = False
        return (self.size.get_value() / 2, self.hardness.get_value() / 100,
                self.opacity.get_value() / 100 * pressure, restore,
                self.follow_edges.get_active(), self.sensitivity.get_value() / 100)

    def press(self, _widget, event):
        if event.button == 2:
            self.pan_origin = (event.x_root, event.y_root,
                               self.scroller.get_hadjustment().get_value(),
                               self.scroller.get_vadjustment().get_value())
            self.cursor = None
            return True
        if event.button != 1 or self.preview.get_active_id() == "original":
            return False
        self.cursor = self.position(event)
        if not (0 <= self.cursor[0] < self.document.width and 0 <= self.cursor[1] < self.document.height):
            return False
        self.document.begin_stroke()
        self.last_point = self.cursor
        self.document.dab(*self.cursor, *self.brush_settings(event))
        self.update_history()
        return True

    def motion(self, _widget, event):
        if self.pan_origin is not None:
            x, y, horizontal, vertical = self.pan_origin
            self.scroller.get_hadjustment().set_value(horizontal + x - event.x_root)
            self.scroller.get_vadjustment().set_value(vertical + y - event.y_root)
            return True
        if self.preview.get_active_id() == "original":
            return False
        self.cursor = self.position(event)
        if self.last_point is not None:
            self.document.line(self.last_point, self.cursor, *self.brush_settings(event))
            self.last_point = self.cursor
        self.area.queue_draw()
        return True

    def release(self, _widget, event):
        if event.button == 1:
            self.last_point = None
            return True
        if event.button == 2:
            self.pan_origin = None
            return True
        return False

    def leave(self, *_):
        self.cursor = None
        self.area.queue_draw()
        return False
