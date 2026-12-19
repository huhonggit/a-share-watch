"""保留原生表格交互，为股票代码及涨跌单元格分别着色。"""
import math
import tkinter as tk
from tkinter import ttk
from sparkline import geometry, make_series, valid_price
from bordered_table import BorderedTreeview

STOCK_ROW_HEIGHT = 50


def quote_color(current, previous):
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool)
               and math.isfinite(value) and value > 0 for value in (current, previous)):
        return None
    return "#d93025" if current > previous else "#008542"


class StockTable(BorderedTreeview):
    def __init__(self, master, *, tags, change_tag, **kwargs):
        super().__init__(master, **kwargs)
        self.code_labels = {}
        self.tag_options = tags
        self.change_tag = change_tag
        self.tag_selects = {}
        self.quote_labels = {}
        self.quote_colors = {}
        self.sparkline_data = {}
        self.sparkline_views = {}
        self._sparkline_cache = {}
        self._visible_rows = set()
        self._previous_rows = set()
        self._paint_timer = None
        self._last_code_press = None
        for event in ("<Configure>", "<Map>", "<<TreeviewSelect>>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.bind(event, lambda _: self.repaint_codes(), add="+")
        self.bind("<Motion>", self._pointer, add="+")
        self.bind("<Destroy>", self._destroy, add="+")

    def repaint_codes(self):
        if self._paint_timer is None and self.winfo_ismapped():
            self._paint_timer = self.after_idle(self._paint_codes)

    def set_quote_color(self, row, current, previous):
        color = quote_color(current, previous)
        if self.quote_colors.get(row) == color:
            return
        if color:
            self.quote_colors[row] = color
        else:
            self.quote_colors.pop(row, None)
        self.repaint_codes()

    def set_sparkline(self, row, snapshot=None):
        if snapshot is None:
            self.sparkline_data.pop(row, None)
        else:
            self.sparkline_data[row] = (make_series(snapshot.closes, snapshot.minutes),
                                        snapshot.previous if valid_price(snapshot.previous) else None)
        self.repaint_codes()

    def set_tag_options(self, tags):
        self.tag_options = tags
        for select in self.tag_selects.values():
            select.configure(values=tags)

    @staticmethod
    def _hide_overlay(widget):
        if getattr(widget, "_cell_bounds", None) is not None:
            widget.place_forget()
            widget._cell_bounds = None

    @staticmethod
    def _place_overlay(widget, x, y, width, height):
        bounds = (x, y, width, height)
        if getattr(widget, "_cell_bounds", None) != bounds:
            widget.place(x=x, y=y, width=width, height=height)
            widget._cell_bounds = bounds

    def _paint_codes(self):
        self._paint_timer = None
        if not self.winfo_ismapped():
            return
        rows = set(self.get_children())
        visible = self.visible_rows()
        current = set(visible)
        if current != self._visible_rows:
            self._previous_rows, self._visible_rows = self._visible_rows, current
        retained = rows & (current | self._previous_rows)
        for row in set(self.code_labels) - retained:
            self.code_labels.pop(row).destroy()
        for row in set(self.tag_selects) - retained:
            self.tag_selects.pop(row).destroy()
        for key in list(self.quote_labels):
            if key[0] not in retained:
                self.quote_labels.pop(key).destroy()
        for row in set(self.quote_colors) - rows:
            self.quote_colors.pop(row, None)
        for row in set(self.sparkline_views) - retained:
            self.sparkline_views.pop(row).destroy()
            self._sparkline_cache.pop(row, None)
        for row in set(self.sparkline_data) - rows:
            self.sparkline_data.pop(row, None)
        for row, label in self.code_labels.items():
            if row not in visible:
                self._hide_overlay(label)
        for row, select in self.tag_selects.items():
            if row not in visible:
                self._hide_overlay(select)
        for (row, _), label in self.quote_labels.items():
            if row not in visible:
                self._hide_overlay(label)
        for row, canvas in self.sparkline_views.items():
            if row not in visible:
                self._hide_overlay(canvas)
        selected = set(self.selection())
        style = ttk.Style(self)
        has_sparkline = "sparkline" in self["columns"]
        for row in visible:
            self._paint_tag(row)
            for column in ("code", "price", "change"):
                color = "#000000" if column == "code" else self.quote_colors.get(row)
                if row in selected:
                    color = ((style.lookup("Treeview", "foreground", ("selected",)) or "#ffffff")
                             if column == "code" else color)
                self._paint_cell(row, column, color, selected, style)
            if has_sparkline:
                self._paint_sparkline(row, selected, style)

    def _paint_tag(self, row):
        box = self.bbox(row, "tag")
        select = self.tag_selects.get(row)
        if not box or box[0] < 0 or box[0] + box[2] > self.winfo_width():
            if select:
                self._hide_overlay(select)
            return
        if select is None:
            select = self.tag_selects[row] = ttk.Combobox(
                self, style="Tag.TCombobox", state="readonly", values=self.tag_options)

            def changed(_):
                if not self.change_tag(row, select.get()) and self.exists(row):
                    select.set(self.set(row, "tag"))

            select.bind("<<ComboboxSelected>>", changed)
            select.bind("<MouseWheel>", lambda event: self._relay(event, "<MouseWheel>"))
        tag = self.set(row, "tag")
        if select.get() != tag:
            select.set(tag)
        x, y, width, height = box
        select_height = min(select.winfo_reqheight(), height - 2)
        top = y + (height - select_height) // 2
        if top + select_height >= self.winfo_height():
            self._hide_overlay(select)
            return
        self._place_overlay(select, x + 5, top, width - 10, select_height)

    def _paint_sparkline(self, row, selected, style):
        box = self.bbox(row, "sparkline")
        canvas = self.sparkline_views.get(row)
        if (not box or box[0] + box[2] <= 2 or box[0] >= self.winfo_width() - 1
                or box[1] >= self.winfo_height() - 1):
            if canvas:
                self._hide_overlay(canvas)
            return
        if canvas is None:
            canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, takefocus=False)
            for sequence in ("<ButtonPress-1>", "<ButtonRelease-1>", "<B1-Motion>", "<MouseWheel>", "<Button-3>"):
                canvas.bind(sequence, lambda event, seq=sequence: self._relay(event, seq))
            self.sparkline_views[row] = canvas
        x, y, width, height = box
        width, height = max(1, width - 2), max(1, height - 2)
        background = style.lookup("Treeview", "background", ("selected",) if row in selected else ()) or "white"
        self._place_overlay(canvas, x + 1, y + 1, width, min(height, self.winfo_height() - y - 1))
        data = self.sparkline_data.get(row, ((), None))
        cache = (width, height, data, background)
        if self._sparkline_cache.get(row) == cache:
            return
        self._sparkline_cache[row] = cache
        canvas.configure(bg=background)
        canvas.delete("all")
        baseline, strokes = geometry(*data, width, height)
        if not strokes:
            canvas.create_text(width / 2, height / 2, text="等待分时", fill="#909399",
                               font=("Microsoft YaHei UI", 9), tags="placeholder")
            return
        if baseline is not None:
            canvas.create_line(6, baseline, width - 6, baseline, fill="#9aa5b1", dash=(3, 3), tags="previous")
        for coordinates, color in strokes:
            if len(coordinates) == 2:
                px, py = coordinates
                canvas.create_oval(px - 1.5, py - 1.5, px + 1.5, py + 1.5, fill=color, outline="", tags="trace")
            else:
                canvas.create_line(*coordinates, fill=color, width=1.5, tags="trace")

    def _paint_cell(self, row, column, color, selected, style):
        labels, key = (self.code_labels, row) if column == "code" else (self.quote_labels, (row, column))
        box = self.bbox(row, column)
        label = labels.get(key)
        if (not color or not box or box[0] + box[2] <= 2 or box[0] >= self.winfo_width() - 1
                or box[1] >= self.winfo_height() - 1):
            if label:
                self._hide_overlay(label)
            return
        if label is None:
            label = tk.Label(self, anchor="w", padx=3, borderwidth=0,
                             font=("Microsoft YaHei UI", 10), takefocus=False,
                             cursor="hand2" if column == "code" else "")
            for sequence in ("<ButtonPress-1>", "<ButtonRelease-1>", "<B1-Motion>",
                             "<MouseWheel>", "<Button-3>"):
                label.bind(sequence, lambda event, seq=sequence: self._relay(event, seq))
            labels[key] = label
        background = style.lookup("Treeview", "background", ("selected",) if row in selected else ()) or "white"
        appearance = (self.set(row, column), color, background)
        if getattr(label, "_cell_appearance", None) != appearance:
            label.configure(text=appearance[0], fg=color, bg=background)
            label._cell_appearance = appearance
        x, y, width, height = box
        self._place_overlay(label, x + 1, y, max(1, width - 2),
                            max(1, min(height - 1, self.winfo_height() - y - 1)))

    def _relay(self, event, sequence):
        x = event.widget.winfo_x() + event.x
        y = event.widget.winfo_y() + event.y
        double = False
        if sequence == "<ButtonPress-1>":
            previous = self._last_code_press
            double = bool(previous and 0 <= event.time - previous[0] <= 500
                          and abs(x - previous[1]) <= 5 and abs(y - previous[2]) <= 5)
            self._last_code_press = None if double else (event.time, x, y)
        options = {"x": x, "y": y, "state": event.state, "time": event.time}
        if sequence == "<MouseWheel>":
            options["delta"] = event.delta
        self.event_generate(sequence, **options)
        if double:
            self.event_generate("<<StockRowDoubleClick>>", x=x, y=y)
        return "break"

    def _pointer(self, event):
        self.configure(cursor="hand2" if self.identify_region(event.x, event.y) == "cell"
                       and self.column(self.identify_column(event.x), "id") in ("code", "name") else "")

    def _destroy(self, event):
        if event.widget is self and self._paint_timer is not None:
            self.after_cancel(self._paint_timer)
            self._paint_timer = None
