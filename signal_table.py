"""信号表只用一个画布绘制，避免切页时系统逐个绘制大量子窗口。"""
import tkinter as tk
from dataclasses import dataclass
from tkinter import font, ttk

from ctk_kit import tokens
from ui_theme import colors, FONT, ElementCheckbutton, MultiTagCombobox, checkbox_images


@dataclass
class SignalRow:
    name: str
    alias: str
    period: str
    source: str
    imported: bool


class SignalTable(tk.Canvas):
    headings = ("信号", "别名", "信号标签", "周期", "来源 TXT", "操作")

    def __init__(self, parent, toggle, choose_tag, edit_alias, delete_signal):
        super().__init__(parent, bg=colors.SURFACE, highlightthickness=0, takefocus=True)
        self.rows = {}
        self.enabled, self.tags, self.options = {}, {}, ()
        self.toggle, self.choose_tag = toggle, choose_tag
        self.edit_alias, self.delete_signal = edit_alias, delete_signal
        self.text_font = font.Font(root=self, font=FONT)
        self.check_images = checkbox_images(self._root(), with_text=True)
        label = ttk.Label(self, text="信号")
        self.tag_select = MultiTagCombobox(self, width=10, takefocus=False)
        self.tag_select.bind("<<MultiComboboxSelected>>", self._tag_selected)
        self.tag_select.bind("<<ComboboxSelected>>", self._tag_selected)
        self.tag_key = None
        self.tag_popdown = None
        self.tag_close_timer = None
        self.tag_scroll_offset = None
        button = ttk.Button(self, text="编辑别名", style="Compact.Accent.TButton", width=7)
        check = ElementCheckbutton(self, text="信号", variable=tk.BooleanVar(master=self), command=lambda: None)
        self.header_height = label.winfo_reqheight() + 12
        self.tag_width, self.tag_height = self.tag_select.winfo_reqwidth(), self.tag_select.winfo_reqheight()
        self.button_width, self.button_height = button.winfo_reqwidth(), button.winfo_reqheight()
        self.row_height = max(check.winfo_reqheight() + 6, self.tag_height + 6, self.button_height)
        for widget in (label, button, check):
            widget.destroy()
        self.actions = {}
        self.action_rows = []
        self.active = None
        self.pressed = None
        self.redraw_timer = None
        self.drawn_width = None
        self.content_width = 0
        self._last_cursor = ""
        self.bind("<Configure>", self._resize)
        self.bind("<Destroy>", self._destroy)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._motion)
        self.bind("<FocusIn>", self._focus_marker)
        self.bind("<FocusOut>", self._focus_marker)
        self.bind("<Unmap>", self.close_tag_dropdown)
        self.bind("<Tab>", lambda _: self._move(1))
        self.bind("<Shift-Tab>", lambda _: self._move(-1))
        self.bind("<ISO_Left_Tab>", lambda _: self._move(-1))
        self.bind("<space>", self._activate)
        self.bind("<Return>", self._activate)
        self.bind("<MouseWheel>", lambda event: self.yview_scroll(-int(event.delta / 120), "units"))

    def set_rows(self, rows, enabled, tags, options):
        self.close_tag_dropdown()
        self.rows, self.enabled, self.tags, self.options = rows, enabled, tags, options
        self.redraw()

    def _resize(self, event):
        if event.width != self.drawn_width:
            self.close_tag_dropdown()
            if self.redraw_timer is not None:
                self.after_cancel(self.redraw_timer)
            self._draw()

    def redraw(self):
        if self.redraw_timer is None:
            self.redraw_timer = self.after_idle(self._draw)

    def refresh_palette(self):
        self.check_images = checkbox_images(self._root(), with_text=True)
        self.redraw()

    def _destroy(self, event):
        if event.widget is self:
            for timer in (self.redraw_timer, self.tag_close_timer):
                if timer is not None:
                    self.after_cancel(timer)

    def _columns(self, width):
        measure = self.text_font.measure
        widths = [measure(heading) + 22 for heading in self.headings]
        for row in self.rows.values():
            actions = self.button_width + 6 + (self.button_width if row.imported else measure("内置") + 2)
            cs = (measure(row.name) + self.check_images["on"].width() + 22, measure(row.alias) + 22,
                  self.tag_width + 20, measure(row.period) + 22, measure(row.source) + 22, actions + 20)
            widths = [max(a, b) for a, b in zip(widths, cs)]
        extra = max(0, width - sum(widths))
        for i, column in enumerate((0, 1, 4)):
            widths[column] += (i + 1) * extra // 3 - i * extra // 3
        left = 10
        starts = []
        for column_width in widths:
            starts.append(left)
            left += column_width
        return starts, left - 10

    def _draw(self):
        self.redraw_timer = None
        self.drawn_width = self.winfo_width()
        starts, self.content_width = self._columns(self.drawn_width)
        self.delete("all")
        self.actions.clear()
        self.action_rows.clear()
        tag_labels = {tag: self._tag_label(tag) for tag in self.options}
        for x, heading in zip(starts, self.headings):
            self._text(x, self.header_height / 2, heading)
        for index, (key, row) in enumerate(self.rows.items()):
            center = self.header_height + (index + .5) * self.row_height
            enabled = self.enabled[key].get()
            color = colors.TEXT if enabled else colors.REGULAR
            icon = self.check_images["on" if enabled else "off"]
            self.action_rows.append([])
            self.create_image(starts[0], center, anchor="w", image=icon, tags=(f"check-icon:{key}",))
            self._text(starts[0] + icon.width(), center, row.name, color, tags=(f"check-label:{key}",))
            check_width = icon.width() + self.text_font.measure(row.name) + 2
            self._action(key, "toggle", starts[0], center, check_width, self.row_height)
            for column, value in ((1, row.alias), (3, row.period), (4, row.source)):
                self._text(starts[column], center, value, color)
            x, y, right, bottom = self._action(key, "tag", starts[2], center, self.tag_width, self.tag_height)
            self.create_rectangle(x, y, right - 1, bottom - 1, fill=colors.INPUT, outline=colors.BORDER)
            tag = self.tags[key].get()
            self._text(x + 8, center, tag_labels.get(tag, tag))
            self.create_polygon(right - 13, center - 2, right - 5, center - 2, right - 9, center + 2, fill=colors.MUTED)
            self._button(key, "alias", starts[5], center, "编辑别名", colors.PRIMARY)
            end = starts[5] + self.button_width + 6
            if row.imported:
                self._button(key, "delete", end, center, "删除", tokens.COLOR_DANGER_SOFT, colors.DANGER)
            else:
                self._text(end, center, "内置", color)
        self.configure(scrollregion=(0, 0, self.content_width, self.header_height + len(self.rows) * self.row_height))
        self._focus_marker()

    def _tag_label(self, tag):
        width = self.tag_width - 24
        if self.text_font.measure(tag) <= width:
            return tag
        for end in range(1, len(tag)):
            if self.text_font.measure(tag[:end] + "…") > width:
                return tag[:end - 1] + "…"
        return tag[:-1] + "…"

    def _text(self, x, y, text, color=colors.REGULAR, anchor="w", tags=()):
        self.create_text(x, y, text=text, fill=color, font=self.text_font, anchor=anchor, tags=tags)

    def _action(self, key, action, x, center, width, height):
        bounds = (x, center - height / 2, x + width, center + height / 2)
        self.actions[key, action] = bounds
        self.action_rows[-1].append((key, action))
        return bounds

    def _button(self, key, action, x, center, label, color, text_color=colors.ON_ACCENT):
        l, t, r, b = self._action(key, action, x, center, self.button_width, self.button_height)
        radius = 4
        self.create_polygon(l, t + radius, l + radius, t, r - radius, t, r, t + radius,
                            r, b - radius, r - radius, b, l + radius, b, l, b - radius,
                            fill=color, smooth=True)
        self._text((l + r) / 2, center, label, text_color, anchor="center")

    def _hit(self, event):
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        index = int((y - self.header_height) // self.row_height)
        if 0 <= index < len(self.action_rows):
            for action in self.action_rows[index]:
                left, top, right, bottom = self.actions[action]
                if left <= x < right and top <= y < bottom:
                    return action
        return None

    def _motion(self, event):
        cursor = "hand2" if self._hit(event) else ""
        if cursor != self._last_cursor:
            self.configure(cursor=cursor)
            self._last_cursor = cursor

    def _press(self, event):
        self.pressed = self._hit(event)
        if self.pressed is not None:
            self.active = self.pressed
            self.focus_set()
            self._focus_marker()

    def _release(self, event):
        pressed, self.pressed = self.pressed, None
        if pressed is not None and pressed == self._hit(event):
            self._activate()

    def _focus_marker(self, _event=None):
        self.delete("key-focus")
        if str(self.tk.call("focus")) != str(self) or not self.actions:
            return
        if self.active not in self.actions:
            self.active = next(iter(self.actions))
        self.create_rectangle(*self.actions[self.active], outline=colors.PRIMARY, dash=(2, 2), tags="key-focus")

    def _move(self, direction):
        actions = list(self.actions)
        if self.active not in self.actions:
            return
        index = actions.index(self.active) + direction
        if not 0 <= index < len(actions):
            self.active = None
            return
        self.active = actions[index]
        left, top, right, bottom = self.actions[self.active]
        width = self.winfo_width()
        horizontal = self.canvasx(0)
        if left < horizontal:
            self.xview_moveto(left / self.content_width)
        elif right > horizontal + width:
            self.xview_moveto((right - width) / self.content_width)
        height = self.winfo_height()
        offset = self.canvasy(0)
        total = self.header_height + len(self.rows) * self.row_height
        if top < offset:
            self.yview_moveto(top / total)
        elif bottom > offset + height:
            self.yview_moveto((bottom - height) / total)
        self._focus_marker()
        return "break"

    def _activate(self, _event=None):
        if self.active not in self.actions:
            return "break"
        key, action = self.active
        if action == "tag":
            self._show_tag_select(key)
        else:
            {"toggle": self.toggle, "alias": self.edit_alias, "delete": self.delete_signal}[action](key)
        return "break"

    def _show_tag_select(self, key):
        if self.tag_popdown is None:
            self.tag_popdown = self.tk.call("ttk::combobox::PopdownWindow", self.tag_select)
            command = self.register(self._tag_popdown_closed)
            self.tk.call("bind", self.tag_popdown, "<Unmap>", command)
        self.tag_key = key
        self.tag_select.configure(values=self.options)
        self.tag_select.set(self.tags[key].get())
        left, top, _, _ = self.actions[key, "tag"]
        offset_x, offset_y = self.canvasx(0), self.canvasy(0)
        self.tag_scroll_offset = (offset_x, offset_y)
        self.tag_select.place(x=int(left - offset_x), y=int(top - offset_y))
        self.tk.call("ttk::combobox::Post", self.tag_select)
        if self.tag_key != key:
            self.tag_select.close_dropdown()

    def close_tag_on_scroll(self):
        if self.tag_key is not None and self.tag_scroll_offset != (self.canvasx(0), self.canvasy(0)):
            self.close_tag_dropdown()

    def _tag_selected(self, _event):
        if self.tag_key is not None:
            self.choose_tag(self.tag_key, list(self.tag_select.get_values()))

    def _tag_popdown_closed(self):
        # Tk 通过事件队列提交选择，等选择事件处理后再回收编辑控件。
        if self.tag_key is not None and self.tag_close_timer is None:
            self.tag_close_timer = self.after_idle(self._finish_tag_edit)

    def _finish_tag_edit(self):
        self.tag_close_timer = None
        if self.tag_key is not None and not self.tk.getboolean(self.tk.call("winfo", "ismapped", self.tag_popdown)):
            self.close_tag_dropdown()

    def close_tag_dropdown(self, _event=None):
        if self.tag_key is not None:
            self.tag_key = None
            focused = str(self.tk.call("focus"))
            restore_focus = focused == str(self.tag_select) or focused.startswith(f"{self.tag_popdown}.")
            self.tag_select.close_dropdown()
            self.tag_select.place_forget()
            if restore_focus and self.winfo_viewable():
                self.focus_set()
