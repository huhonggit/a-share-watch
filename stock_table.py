"""保留原生表格交互，为股票代码及涨跌单元格分别着色。"""
import math
import tkinter as tk
from tkinter import ttk
from sparkline import geometry, join_strokes, make_series, valid_price
from bordered_table import BorderedTreeview
from ui_theme import colors, TagCombobox

STOCK_ROW_HEIGHT = 50


def quote_color(current, previous):
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool)
               and math.isfinite(value) and value > 0 for value in (current, previous)):
        return None
    return colors.DANGER if current > previous else colors.SUCCESS


class StockTable(BorderedTreeview):
    def __init__(self, master, *, tags, change_tag, **kwargs):
        super().__init__(master, **kwargs)
        self.code_labels = {}
        self.tag_options = tags
        self.change_tag = change_tag
        self.tag_selects = {}
        self.quote_labels = {}
        self.quote_colors = {}
        self._row_values = {}
        self.sparkline_data = {}
        self.sparkline_views = {}
        self._sparkline_series = {}
        self._sparkline_cache = {}
        self._visible_rows = set()
        self._previous_rows = set()
        self._overlay_pool = {kind: [] for kind in ("code", "quote", "tag", "sparkline")}
        self._dirty_rows = set()
        self._paint_all = False
        self._last_code_press = None
        self._pointer_cursor = self.cget("cursor")
        self._cell_style = ttk.Style(self)
        self.bind("<<TreeviewSelect>>", lambda _: self.repaint_codes(), add="+")
        self.bind("<Motion>", self._pointer, add="+")

    def repaint_codes(self):
        self._paint_all = True
        self._schedule_redraw()

    def repaint_row(self, row):
        if row in self._visible_rows:
            self._dirty_rows.add(row)
            self._schedule_redraw()

    def delete(self, *rows):
        super().delete(*rows)
        removed = set(rows)
        self._discard_overlays(removed)
        self._dirty_rows.difference_update(removed)
        for row in removed:
            self.quote_colors.pop(row, None)
            self.sparkline_data.pop(row, None)
            self._row_values.pop(row, None)

    def item(self, item, option=None, **kwargs):
        if option is None and len(kwargs) == 1 and isinstance(kwargs.get("values"), (list, tuple)):
            values = tuple(kwargs["values"])
            if self._row_values.get(item) == values:
                return {}
            result = super().item(item, values=values)
            self._row_values[item] = values
            self.repaint_row(item)
            return result
        result = super().item(item, option, **kwargs)
        if kwargs:
            self._row_values.pop(item, None)
        return result

    def set(self, item, column=None, value=None):
        result = super().set(item, column, value)
        if value is not None:
            self._row_values.pop(item, None)
            if column in ("tag", "code", "price", "change"):
                self.repaint_row(item)
        return result

    def set_quote_color(self, row, current, previous):
        color = quote_color(current, previous)
        if self.quote_colors.get(row) == color:
            return
        if color:
            self.quote_colors[row] = color
        else:
            self.quote_colors.pop(row, None)
        self.repaint_row(row)

    def set_sparkline(self, row, snapshot=None):
        data = None if snapshot is None else (
            tuple(snapshot.closes), None if snapshot.minutes is None else tuple(snapshot.minutes),
            snapshot.previous if valid_price(snapshot.previous) else None)
        if self.sparkline_data.get(row) == data:
            return
        if data is None:
            self.sparkline_data.pop(row, None)
        else:
            self.sparkline_data[row] = data
        self._sparkline_series.pop(row, None)
        self.repaint_row(row)

    def set_tag_options(self, tags):
        self.tag_options = tags
        for select in (*self.tag_selects.values(), *self._overlay_pool["tag"]):
            select.configure(values=tags)

    def refresh_palette(self, old_quote_colors):
        updated = dict(zip(old_quote_colors, (colors.DANGER, colors.SUCCESS)))
        self.quote_colors = {key: updated.get(value, value) for key, value in self.quote_colors.items()}
        self._sparkline_cache.clear()
        self.repaint_codes()

    def close_tag_dropdowns(self):
        for select in self.tag_selects.values():
            select.close_dropdown()

    @staticmethod
    def _hide_overlay(widget):
        if getattr(widget, "_cell_bounds", None) is not None:
            if isinstance(widget, TagCombobox):
                widget.close_dropdown()
            widget.place_forget()
            widget._cell_bounds = None

    @staticmethod
    def _place_overlay(widget, x, y, width, height):
        bounds = (x, y, width, height)
        previous = getattr(widget, "_cell_bounds", None)
        if previous != bounds:
            if previous is not None and isinstance(widget, TagCombobox):
                widget.close_dropdown()
            widget.place(x=x, y=y, width=width, height=height)
            widget._cell_bounds = bounds

    def _discard_overlays(self, removed):
        for row in removed:
            for kind, widgets in (("code", self.code_labels), ("tag", self.tag_selects),
                                  ("sparkline", self.sparkline_views)):
                widget = widgets.pop(row, None)
                if widget is not None:
                    self._release_overlay(kind, widget)
            for column in ("price", "change"):
                widget = self.quote_labels.pop((row, column), None)
                if widget is not None:
                    self._release_overlay("quote", widget)
            self._sparkline_series.pop(row, None)
            self._sparkline_cache.pop(row, None)

    def _release_overlay(self, kind, widget):
        pool = self._overlay_pool[kind]
        limit = len(self._visible_rows) * (2 if kind == "quote" else 1)
        if len(pool) >= limit or (kind == "tag" and (widget.instate(("focus",)) or widget.instate(("pressed",)))):
            if kind == "tag":
                widget.close_dropdown()
            widget.destroy()
            return
        self._hide_overlay(widget)
        if kind == "tag":
            widget.stock_row = None
        pool.append(widget)

    def _update_visible_rows(self, current):
        if current != self._visible_rows:
            self._discard_overlays(self._previous_rows - (current | self._visible_rows))
            for row in self._visible_rows - current:
                for widget in (self.code_labels.get(row), self.tag_selects.get(row), self.sparkline_views.get(row),
                               self.quote_labels.get((row, "price")), self.quote_labels.get((row, "change"))):
                    if widget is not None:
                        self._hide_overlay(widget)
            self._previous_rows, self._visible_rows = self._visible_rows, current

    def _draw_overlays(self, rows, width, height, viewport_changed):
        if viewport_changed:
            self._update_visible_rows(set(rows))
        if not (viewport_changed or self._paint_all):
            rows = tuple(row for row in rows if row in self._dirty_rows)
        self._dirty_rows.clear()
        self._paint_all = False
        if not rows:
            return
        selected = set(self.selection())
        style = self._cell_style
        backgrounds = tuple(style.lookup("Treeview", "background", state) or colors.SURFACE
                            for state in ((), ("selected",)))
        selected_code = style.lookup("Treeview", "foreground", ("selected",)) or colors.TEXT
        has_sparkline = "sparkline" in self["columns"]
        size = (width, height)
        for row in rows:
            self._paint_tag(row, size)
            background = backgrounds[row in selected]
            code_color = selected_code if row in selected else colors.ACTIVE
            self._paint_cell(row, "code", code_color, background, size)
            quote = self.quote_colors.get(row)
            for column in ("price", "change"):
                self._paint_cell(row, column, quote, background, size)
            if has_sparkline:
                self._paint_sparkline(row, background, size)

    def _paint_tag(self, row, size):
        box = self.bbox(row, "tag")
        select = self.tag_selects.get(row)
        width, height = size
        if not box or box[0] < 0 or box[0] + box[2] > width:
            if select:
                self._hide_overlay(select)
            return
        if select is None:
            pool = self._overlay_pool["tag"]
            if pool:
                select = pool.pop()
            else:
                select = TagCombobox(self, values=self.tag_options)
                select.bind("<<ComboboxSelected>>", self._tag_changed)
                select.bind("<MouseWheel>", lambda event: self._relay(event, "<MouseWheel>"))
            select.stock_row = row
            self.tag_selects[row] = select
        tag = self.set(row, "tag")
        if select.get() != tag:
            select.set(tag)
        x, y, cell_width, cell_height = box
        select_height = min(select.winfo_reqheight(), cell_height - 2)
        top = y + (cell_height - select_height) // 2
        if top + select_height >= height:
            self._hide_overlay(select)
            return
        self._place_overlay(select, x + 5, top, cell_width - 10, select_height)

    def _tag_changed(self, event):
        select = event.widget
        row = select.stock_row
        if row is not None and not self.change_tag(row, select.get()) and self.exists(row):
            select.set(self.set(row, "tag"))

    def _paint_sparkline(self, row, background, size):
        box = self.bbox(row, "sparkline")
        canvas = self.sparkline_views.get(row)
        table_width, table_height = size
        if (not box or box[0] + box[2] <= 2 or box[0] >= table_width - 1
                or box[1] >= table_height - 1):
            if canvas:
                self._hide_overlay(canvas)
            return
        if canvas is None:
            pool = self._overlay_pool["sparkline"]
            if pool:
                canvas = pool.pop()
            else:
                canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, takefocus=False)
                self._bind_overlay_mouse(canvas)
            self.sparkline_views[row] = canvas
        x, y, width, height = box
        width, height = max(1, width - 2), max(1, height - 2)
        self._place_overlay(canvas, x + 1, y + 1, width, min(height, table_height - y - 1))
        data = self.sparkline_data.get(row)
        cache = (width, height, data, background)
        if self._sparkline_cache.get(row) == cache:
            return
        self._sparkline_cache[row] = cache
        canvas.configure(bg=background)
        canvas.delete("all")
        if data is None:
            series, previous = (), None
        else:
            closes, minutes, previous = data
            if row not in self._sparkline_series:
                self._sparkline_series[row] = make_series(closes, minutes)
            series = self._sparkline_series[row]
        baseline, strokes = geometry(series, previous, width, height, colors=(colors.DANGER, colors.SUCCESS, colors.ACTIVE))
        if not strokes:
            canvas.create_text(width / 2, height / 2, text="等待分时", fill=colors.MUTED,
                               font=("Microsoft YaHei UI", 9), tags="placeholder")
            return
        if baseline is not None:
            canvas.create_line(6, baseline, width - 6, baseline, fill=colors.MUTED, dash=(3, 3), tags="previous")
        for coordinates, color in join_strokes(strokes):
            if len(coordinates) == 2:
                px, py = coordinates
                canvas.create_oval(px - 1.5, py - 1.5, px + 1.5, py + 1.5, fill=color, outline="", tags="trace")
            else:
                canvas.create_line(*coordinates, fill=color, width=1.5, tags="trace")

    def _paint_cell(self, row, column, color, background, size):
        labels, key = (self.code_labels, row) if column == "code" else (self.quote_labels, (row, column))
        box = self.bbox(row, column) if color else ()
        label = labels.get(key)
        table_width, table_height = size
        if (not box or box[0] + box[2] <= 2 or box[0] >= table_width - 1
                or box[1] >= table_height - 1):
            if label:
                self._hide_overlay(label)
            return
        if label is None:
            pool = self._overlay_pool["code" if column == "code" else "quote"]
            if pool:
                label = pool.pop()
            else:
                label = tk.Label(self, anchor="w", padx=3, borderwidth=0,
                                 font=("Consolas", 9) if column == "code" else ("Microsoft YaHei UI", 10), takefocus=False,
                                 cursor="hand2" if column == "code" else "")
                self._bind_overlay_mouse(label)
            labels[key] = label
        appearance = (self.set(row, column), color, background)
        if getattr(label, "_cell_appearance", None) != appearance:
            label.configure(text=appearance[0], fg=color, bg=background)
            label._cell_appearance = appearance
        x, y, width, height = box
        self._place_overlay(label, x + 1, y, max(1, width - 2),
                            max(1, min(height - 1, table_height - y - 1)))

    def _bind_overlay_mouse(self, widget):
        for sequence in ("<ButtonPress-1>", "<ButtonRelease-1>", "<B1-Motion>", "<MouseWheel>", "<Button-3>"):
            widget.bind(sequence, lambda event, seq=sequence: self._relay(event, seq))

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
        cursor = "hand2" if (self.identify_region(event.x, event.y) == "cell"
                            and self.column(self.identify_column(event.x), "id") in ("code", "name")) else ""
        if cursor != self._pointer_cursor:
            self.configure(cursor=cursor)
            self._pointer_cursor = cursor
