"""为原生 Treeview 绘制行列边框，保留列宽拖动、选择和滚动行为。"""
import tkinter as tk
from tkinter import ttk

from ui_theme import colors


class BorderedTreeview(ttk.Treeview):
    def __init__(self, master, **kwargs):
        scroll = {axis: kwargs.pop(axis + "scrollcommand", None) for axis in ("x", "y")}
        self._grid_timer = None
        self._grid_lines = []
        self._grid_boxes = []
        self._viewport = None
        self._last_border_press = None
        self._scroll_callbacks = {}
        self._scroll_ranges = {}
        self._grid_ready = False
        super().__init__(master, **kwargs)
        self._grid_ready = True
        self.configure(**{axis + "scrollcommand": callback for axis, callback in scroll.items()})
        for event in ("<Configure>", "<Map>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.bind(event, lambda _: self.redraw_borders(), add="+")
        self.bind("<Destroy>", self._destroy_borders, add="+")

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        if self._grid_ready:
            for axis in ("x", "y"):
                key = axis + "scrollcommand"
                if key in kwargs:
                    self._scroll_ranges.pop(axis, None)
                    self._scroll_callbacks[axis] = kwargs[key]
                    kwargs[key] = lambda *args, axis=axis: self._scrolled(axis, args)
        return super().configure(cnf, **kwargs)

    config = configure

    def _scrolled(self, axis, args):
        if self._scroll_ranges.get(axis) == args:
            return
        self._scroll_ranges[axis] = args
        self.redraw_borders()
        callback = self._scroll_callbacks.get(axis)
        if callable(callback):
            callback(*args)
        elif callback:
            self.tk.call(*self.tk.splitlist(callback), *args)

    def insert(self, *args, **kwargs):
        row = super().insert(*args, **kwargs)
        self.redraw_borders()
        return row

    def delete(self, *items):
        super().delete(*items)
        self.redraw_borders()

    def redraw_borders(self):
        self._viewport = None
        self._schedule_redraw()

    def _schedule_redraw(self):
        if self._grid_ready and self._grid_timer is None and self.winfo_ismapped():
            self._grid_timer = self.after_idle(self._redraw_viewport)

    def visible_rows(self):
        height = self.winfo_height()
        row_height = int(ttk.Style(self).lookup(self.cget("style") or "Treeview", "rowheight") or 20)
        # 半行步长能覆盖上下缘的部分可见行。
        rows = dict.fromkeys(self.identify_row(y) for y in range(1, height, max(1, row_height // 2)))
        rows[self.identify_row(height - 2)] = None
        rows.pop("", None)
        return rows

    def _redraw_viewport(self):
        self._grid_timer = None
        if not self.winfo_ismapped():
            return
        viewport_changed = self._viewport is None
        if viewport_changed:
            width, height = self.winfo_width(), self.winfo_height()
            rows = tuple(self.visible_rows()) if width > 2 and height > 2 else ()
            self._viewport = (rows, width, height)
        rows, width, height = self._viewport
        self._draw_overlays(rows, width, height, viewport_changed)
        if viewport_changed:
            self._draw_borders(rows, width, height)

    def _draw_overlays(self, rows, width, height, viewport_changed):
        pass

    def _draw_borders(self, rows, width, height):
        boxes = []
        if rows:
            visible = [(row, box) for row in rows if (box := self.bbox(row))]
            if visible:
                top = max(1, min(box[1] for _, box in visible))
                bottom = min(height - 1, max(box[1] + box[3] for _, box in visible))
                for _, box in visible:
                    y = box[1] + box[3] - 1
                    if top <= y < height - 1:
                        boxes.append((1, y, width - 2, 1))
                boxes.append((1, top - 1, width - 2, 1))
                columns = self["displaycolumns"]
                if columns == ("#all",):
                    columns = self["columns"]
                for column in columns:
                    box = self.bbox(visible[0][0], column)
                    if box:
                        x = box[0] + box[2] - 1
                        if 1 < x < width - 1:
                            boxes.append((x, top, 1, max(1, bottom - top)))
        if boxes == self._grid_boxes:
            return
        previous = self._grid_boxes
        self._grid_boxes = boxes
        for index, box in enumerate(boxes):
            if index < len(previous) and box == previous[index]:
                continue
            if index == len(self._grid_lines):
                line = tk.Frame(self, background=colors.BORDER, borderwidth=0, takefocus=False)
                for sequence in ("<ButtonPress-1>", "<ButtonRelease-1>", "<B1-Motion>", "<MouseWheel>", "<Button-3>"):
                    line.bind(sequence, lambda event, seq=sequence: self._relay_border(event, seq))
                self._grid_lines.append(line)
            line = self._grid_lines[index]
            line.place(x=box[0], y=box[1], width=box[2], height=box[3])
            line.lift()
        for line in self._grid_lines[len(boxes):len(previous)]:
            line.place_forget()

    def _relay_border(self, event, sequence):
        relay = getattr(self, "_relay", None)
        if relay:
            return relay(event, sequence)
        options = {"x": event.widget.winfo_x() + event.x, "y": event.widget.winfo_y() + event.y,
                   "state": event.state, "time": event.time}
        double = False
        if sequence == "<ButtonPress-1>":
            previous = self._last_border_press
            double = bool(previous and 0 <= event.time - previous[0] <= 500
                          and abs(options["x"] - previous[1]) <= 5 and abs(options["y"] - previous[2]) <= 5)
            self._last_border_press = None if double else (event.time, options["x"], options["y"])
        if sequence == "<MouseWheel>":
            options["delta"] = event.delta
        self.event_generate(sequence, **options)
        if double:
            self.event_generate("<<BorderedRowDoubleClick>>", x=options["x"], y=options["y"])
        return "break"

    def _destroy_borders(self, event):
        if event.widget is self:
            self._grid_ready = False
            if self._grid_timer is not None:
                self.after_cancel(self._grid_timer)
                self._grid_timer = None
