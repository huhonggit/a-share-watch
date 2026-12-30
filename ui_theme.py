"""桌面 Kit 组件，以及原生表格与输入控件使用的共享调色板。"""
import tkinter as tk
from contextlib import suppress
from tkinter import simpledialog, ttk
from types import SimpleNamespace

import ctk_kit as kit
from ctk_kit import tokens
from ctk_kit.core.win32 import clear_window_alpha

DEFAULT_SKIN = "light"
PAGE_MARGIN = 12
CONTROL_RADIUS = 4
SKIN_LABELS = {"light": "浅色", "dark": "深色"}
_DARK_SKIN = kit.theming.current_palette()
_LIGHT_OVERRIDES = {
    "COLOR_BG": "#f5f7fa",
    "COLOR_SIDE": "#eef3f9",
    "COLOR_TITLEBAR": "#fdfdff",
    "COLOR_CARD": "#fefeff",
    "COLOR_INPUT": "#fcfdff",
    "COLOR_BORDER": "#e4e7ed",
    "COLOR_BORDER_STRONG": "#dcdfe6",
    "COLOR_BORDER_INPUT": "#ccd3de",
    "COLOR_BORDER_INPUT_HOVER": "#9eafc4",
    "COLOR_BORDER_SUBTLE_HOVER": "#9aabc0",
    "COLOR_TEXT": "#303133",
    "COLOR_TEXT_SOFT": "#606266",
    "COLOR_MUTED": "#727785",
    "COLOR_FAINT": "#909399",
    "COLOR_ACCENT": "#176bcc",
    "COLOR_ACCENT_HOVER": "#125bab",
    "COLOR_ACTIVE": "#237ccc",
    "COLOR_ACTIVE_HOVER": "#d9ecff",
    "COLOR_SOFT_HOVER": "#ecf5ff",
    "COLOR_SEGMENT_BUTTON": "#317fd3",
    "COLOR_HOVER_FAINT": "#f0f5fb",
    "COLOR_DANGER": "#a51f2b",
    "COLOR_DANGER_SOFT": "#f7d0d5",
    "COLOR_DANGER_SOFT_HOVER": "#f1bec5",
    "COLOR_SUCCESS": "#008542",
    "COLOR_WARNING": "#946200",
    "COLOR_SCROLLBAR": "#bec8d5",
    "COLOR_SCROLLBAR_HOVER": "#96a3b5",
}
# Kit reassigns live colors by their previous value, so aliases must move together.
_light_by_dark = {_DARK_SKIN[name]: value for name, value in _LIGHT_OVERRIDES.items()}
_LIGHT_SKIN = {name: _light_by_dark.get(value, value) for name, value in _DARK_SKIN.items()}
# Kit's input and secondary button share a dark token. Use appearance pairs for
# buttons so a light input can stay white while button fills remain distinct.
_SECONDARY_BUTTON_STYLE = {
    "fg_color": ("#cee0f7", _DARK_SKIN["COLOR_SOFT"]),
    "hover_color": ("#b6d1f2", _DARK_SKIN["COLOR_SOFT_HOVER"]),
    "border_color": ("#6f94bf", _DARK_SKIN["COLOR_SOFT"]),
    "text_color": ("#203e65", _DARK_SKIN["COLOR_TEXT"]),
}
_COLOR_ROLES = {
    "BG": "COLOR_BG",
    "SURFACE": "COLOR_CARD",
    "INPUT": "COLOR_INPUT",
    "PRIMARY": "COLOR_ACCENT",
    "PRIMARY_HOVER": "COLOR_ACCENT_HOVER",
    "PRIMARY_LIGHT": "COLOR_SOFT_HOVER",
    "ACTIVE": "COLOR_ACTIVE",
    "ON_ACCENT": "COLOR_ACCENT_TEXT",
    "TEXT": "COLOR_TEXT",
    "REGULAR": "COLOR_TEXT_SOFT",
    "MUTED": "COLOR_MUTED",
    "DISABLED": "COLOR_FAINT",
    "BORDER": "COLOR_BORDER_STRONG",
    "LINE": "COLOR_BORDER",
    "SUCCESS": "COLOR_SUCCESS",
    "WARNING": "COLOR_WARNING",
    "DANGER": "COLOR_DANGER",
}
_CONTROL_COLORS = {
    "light": {
        "TAB_BG": "#e4edf9", "TAB_TEXT": "#253952", "TAB_HOVER": "#d0e2f9",
        "TAB_SELECTED": "#176bcc", "TAB_SELECTED_HOVER": "#125bab",
        "MENU_BG": "#ffffff", "MENU_HOVER": "#dcecff", "MENU_SELECTED": "#c6dfff",
    },
    "dark": {
        "TAB_BG": "#242d3b", "TAB_TEXT": "#e9eff8", "TAB_HOVER": "#314359",
        "TAB_SELECTED": "#3a659a", "TAB_SELECTED_HOVER": "#305985",
        "MENU_BG": "#232a36", "MENU_HOVER": "#3a4860", "MENU_SELECTED": "#365783",
    },
}
colors = SimpleNamespace(**{name: getattr(tokens, token) for name, token in _COLOR_ROLES.items()},
                         **_CONTROL_COLORS[DEFAULT_SKIN])
FONT = ("Microsoft YaHei UI", 10)


class DesktopWindow(kit.App):
    """Keep the existing window settings in screen pixels."""

    def minsize(self, width=None, height=None):
        if width is None:
            return self.wm_minsize()
        super().minsize(round(self._reverse_window_scaling(width)),
                        round(self._reverse_window_scaling(height)))
        self.wm_minsize(width, height)

    def maxsize(self, width=None, height=None):
        if width is None:
            return self.wm_maxsize()
        super().maxsize(round(self._reverse_window_scaling(width)),
                        round(self._reverse_window_scaling(height)))
        self.wm_maxsize(width, height)

    def geometry(self, value=None):
        return self.wm_geometry(value)

    def destroy(self):
        # Kit's fast Tcl teardown bypasses Tk's default-root and CTk's widget cleanup.
        self._cancel_pending_afters()
        kit.CTk.destroy(self)
        appearance = kit.ctk.AppearanceModeTracker
        if self in appearance.app_list:
            appearance.app_list.remove(self)
        if not appearance.app_list:
            appearance.update_loop_running = False
        scaling = kit.ctk.ScalingTracker
        for window in tuple(scaling.window_dpi_scaling_dict):
            if window.tk is self.tk:
                scaling.window_dpi_scaling_dict.pop(window, None)
                scaling.window_widgets_dict.pop(window, None)
        if not scaling.window_widgets_dict:
            scaling.update_loop_running = False


def create_desktop_window():
    return DesktopWindow(appearance=DEFAULT_SKIN, backdrop="none", icon=False, notifier=False,
                         remember_geometry=False, remember_theme=False, fg_color=colors.BG)


def secondary_button(parent, text, command, **kwargs):
    button = kit.SecondaryButton(parent, text, command, border_width=1, **kwargs)
    button.configure(**_SECONDARY_BUTTON_STYLE, corner_radius=CONTROL_RADIUS)
    return button


def primary_button(parent, text, command, **kwargs):
    button = kit.PrimaryButton(parent, text, command, radius=CONTROL_RADIUS, **kwargs)
    button.configure(corner_radius=CONTROL_RADIUS)
    return button


def danger_button(parent, text, command, **kwargs):
    button = kit.DangerButton(parent, text, command, **kwargs)
    button.configure(corner_radius=CONTROL_RADIUS)
    return button


def input_entry(parent, **kwargs):
    return kit.CTkEntry(parent, corner_radius=CONTROL_RADIUS, **kwargs)


class DesktopCollapsible(kit.Collapsible):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self.header.configure(fg_color=_SECONDARY_BUTTON_STYLE["fg_color"])
        self.button.configure(**_SECONDARY_BUTTON_STYLE, border_width=1, corner_radius=CONTROL_RADIUS,
                              bg_color=_SECONDARY_BUTTON_STYLE["fg_color"])


class DesktopTabs(kit.Tabs):
    """Switch both clicked and programmatic tabs without keeping an old page mapped."""

    def __init__(self, master, **kwargs):
        super().__init__(master, anchor="nw", **kwargs)
        self._segmented_button.configure(corner_radius=CONTROL_RADIUS)
        self._segmented_button.configure(font=("Microsoft YaHei UI", 13, "bold"))
        for button in self._segmented_button._buttons_dict.values():
            button.configure(width=90)
        self.apply_skin()

    def _set_grid_segmented_button(self):
        self._segmented_button.grid(row=1, rowspan=2, column=0, sticky="nsw",
                                    padx=PAGE_MARGIN)

    def _set_grid_current_tab(self):
        self._tab_dict[self._current_name].grid(
            row=3, column=0, sticky="nsew", padx=PAGE_MARGIN,
            pady=self._apply_widget_scaling(max(self._corner_radius, self._border_width)))

    def apply_skin(self):
        self.configure(segmented_button_fg_color=colors.TAB_BG,
                       segmented_button_unselected_color=colors.TAB_BG,
                       segmented_button_unselected_hover_color=colors.TAB_HOVER,
                       segmented_button_selected_color=colors.TAB_SELECTED,
                       segmented_button_selected_hover_color=colors.TAB_SELECTED_HOVER)
        self._paint(self.get())

    def _paint(self, current):
        for name, button in self._segmented_button._buttons_dict.items():
            button.configure(text_color=colors.ON_ACCENT if name == current else colors.TAB_TEXT)

    def set(self, name):
        self.tab(name)  # Validate the name before changing the active page.
        if name != self.get():
            # The pinned CTkTabview.set leaves the old tab mapped for 100 ms.
            self._segmented_button.set(name)
            self._segmented_button_callback(name)

    def _tab_changed(self):
        self._paint(self.get())
        super()._tab_changed()


class ThemedOptionMenu(kit.CTkOptionMenu):
    """匹配当前皮肤的候选行和面板底色。"""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self.apply_skin()

    def apply_skin(self):
        self.configure(fg_color=colors.INPUT, text_color=colors.TEXT,
                       corner_radius=CONTROL_RADIUS,
                       dropdown_fg_color=colors.MENU_BG, dropdown_hover_color=colors.MENU_HOVER,
                       dropdown_text_color=colors.TEXT, dropdown_font=("Microsoft YaHei UI", 13))

    def _build_rows(self, listing):
        listing.master.configure(fg_color=colors.MENU_BG, corner_radius=CONTROL_RADIUS)
        for widget in (listing, listing.canvas, listing.inner):
            widget.configure(bg=colors.MENU_BG)
        super()._build_rows(listing)

    def _row_fg_color(self, value):
        return colors.MENU_SELECTED if value == self.get() else "transparent"

    def _start_open_anim(self):
        with suppress(tk.TclError):
            self._popup.attributes("-alpha", 1.0)
        with suppress(tk.TclError, OSError):
            clear_window_alpha(self._popup)

    def _close_menu(self, _event=None, *, animate=False):
        # Kit's fade-out uses its built-in dark panel color.
        super()._close_menu(_event, animate=False)


def card_content(parent, title, *, fill="x", expand=False, padx=0, pady=0):
    card = kit.Card(parent, inside_title=title)
    card.pack(fill=fill, expand=expand, padx=padx, pady=pady)
    content = kit.Frame(card, fg_color="transparent")
    content.pack(fill="both", expand=True, padx=16, pady=(8, 10))
    return content


def checkbox_images(root, *, with_text=False):
    """按 Tk 当前 DPI 绘制透明背景的方框，有文字时保留间距。"""
    if not hasattr(root, "_element_checkbox_images"):
        root._element_checkbox_images = {}
    cache = root._element_checkbox_images
    key = (colors.BG, with_text)
    if key in cache:
        return cache[key]
    scale = max(1, float(root.tk.call("tk", "scaling")) / (4 / 3))
    size = round(14 * scale)
    gap = round(8 * scale) if with_text else 0

    def near_segment(x, y, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
        return (x - a[0] - t * dx) ** 2 + (y - a[1] - t * dy) ** 2 <= .6 ** 2

    images = {}
    for state in ("off", "hover", "on", "mixed", "disabled-off", "disabled-on", "disabled-mixed"):
        disabled = state.startswith("disabled-")
        mark = state.removeprefix("disabled-")
        selected = mark in ("on", "mixed")
        fill = colors.BG if disabled else colors.ACTIVE if selected else colors.INPUT
        border = colors.BORDER if disabled or state == "off" else colors.PRIMARY
        ink = colors.DISABLED if disabled else colors.ON_ACCENT
        image = tk.PhotoImage(master=root, width=size + gap, height=size)
        for row in range(size):
            pixels = []
            for column in range(size):
                x, y = (column + .5) * 14 / size, (row + .5) * 14 / size

                def inside(inset):
                    radius = max(0, 2 - inset)
                    cx, cy = min(12, max(2, x)), min(12, max(2, y))
                    return (inset <= x <= 14 - inset and inset <= y <= 14 - inset
                            and (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2)

                if not inside(0):
                    continue
                if not pixels:
                    left = column
                color = fill if inside(1) else border
                if selected and inside(1):
                    if mark == "mixed" and 3 <= x <= 11 and 6 <= y <= 8:
                        color = ink
                    elif mark == "on" and (near_segment(x, y, (3.5, 7), (6, 9.5))
                                            or near_segment(x, y, (6, 9.5), (10.5, 4.5))):
                        color = ink
                pixels.append(color)
            if pixels:
                image.put("{" + " ".join(pixels) + "}", to=(left, row))
        images[state] = image
    cache[key] = images
    return images


class ElementCheckbutton(tk.Checkbutton):
    """保留原生变量、点击和键盘切换，用图像呈现蓝色勾选及半选状态。"""

    def __init__(self, parent, *, text, variable, command):
        self._ready, self._hover = False, False
        self._variable = variable
        super().__init__(parent, text=text, variable=variable, command=command,
                         indicatoron=False, compound="left", onvalue=True, offvalue=False,
                         tristatevalue=-1, selectcolor=colors.SURFACE, bg=colors.SURFACE, fg=colors.REGULAR,
                         activebackground=colors.SURFACE, activeforeground=colors.TEXT, disabledforeground=colors.DISABLED,
                         font=FONT, anchor="w", relief="flat", offrelief="flat", overrelief="flat",
                         borderwidth=0, highlightthickness=0, padx=1, pady=3, takefocus=True, cursor="hand2")
        self._images = checkbox_images(self._root(), with_text=bool(text))
        self._trace = variable.trace_add("write", self._refresh)
        self.bind("<Enter>", lambda _: self._set_hover(True))
        self.bind("<Leave>", lambda _: self._set_hover(False))
        self.bind("<FocusIn>", self._refresh)
        self.bind("<FocusOut>", self._refresh)
        self.bind("<Destroy>", self._destroyed)
        self._ready = True
        self._refresh()

    def _set_hover(self, value):
        self._hover = value
        self._refresh()

    def _refresh(self, *_):
        if not self._ready:
            return
        disabled = str(self.cget("state")) == "disabled"
        mixed = str(self._variable.get()) == str(self.cget("tristatevalue"))
        selected = self._variable.get() == 1 or mixed
        off = "hover" if self._hover or self.focus_get() == self else "off"
        prefix = "disabled-" if disabled else ""
        if disabled:
            off = "off"
        super().configure(image=self._images[prefix + off], selectimage=self._images[prefix + "on"],
                          tristateimage=self._images[prefix + "mixed"],
                          fg=colors.DISABLED if disabled else colors.TEXT if selected else colors.REGULAR,
                          cursor="arrow" if disabled else "hand2")

    def configure(self, cnf=None, **kwargs):
        result = super().configure(cnf, **kwargs)
        if self._ready and (cnf or "state" in kwargs or "variable" in kwargs or "tristatevalue" in kwargs):
            self._refresh()
        return result

    config = configure

    def _destroyed(self, event):
        if event.widget == self:
            self._ready = False
            self._variable.trace_remove("write", self._trace)


class TagCombobox(ttk.Combobox):
    """关闭随表格滚动或切页而隐藏的标签下拉。"""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, style="Tag.TCombobox", state="readonly",
                         postcommand=self._prepare_dropdown, **kwargs)
        self._dropdown = None
        self.bind("<Unmap>", self.close_dropdown, add="+")

    def _prepare_dropdown(self):
        if self._dropdown is not None:
            style_native_dropdown(self)
            return
        self._dropdown = self.tk.call("ttk::combobox::PopdownWindow", self)
        style_native_dropdown(self)
        # 在 Tk 的 Unmap 恢复逻辑之后清理旧下拉自己的捕获，保留其它窗口的捕获。
        tag = "TagComboboxPopdown"
        self.tk.call("bind", tag, "<Unmap>", "if {[string equal [grab current %W] %W]} {grab release %W}")
        tags = self.tk.splitlist(self.tk.call("bindtags", self._dropdown))
        self.tk.call("bindtags", self._dropdown, (*tags, tag))

    def close_dropdown(self, _event=None):
        # 下拉列表是独立的 Tk 窗口，隐藏输入框不会自动释放它的鼠标捕获。
        popdown = self._dropdown
        if popdown is not None and self.tk.getboolean(self.tk.call("winfo", "exists", popdown)):
            if (self.tk.getboolean(self.tk.call("winfo", "ismapped", popdown))
                    or str(self.tk.call("grab", "current", self)) == str(popdown)):
                self.tk.call("ttk::combobox::Unpost", self)


class MultiTagCombobox(TagCombobox):
    """标签多选下拉，保留原生 Combobox 的弹出窗口和滚动清理。"""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self._selected_tags = []
        self._multi_bindtag = "MultiTagCombobox"
        self._multi_bind_ready = False

    def set(self, value):
        if isinstance(value, str):
            values = [item for item in value.split("、") if item]
        else:
            values = list(value or ())
        self._selected_tags = list(dict.fromkeys(values))
        super().set("、".join(self._selected_tags))
        self._sync_listbox()

    def get_values(self):
        self._sync_from_listbox()
        return tuple(self._selected_tags)

    def _prepare_dropdown(self):
        super()._prepare_dropdown()
        listbox = f"{self._dropdown}.f.l"
        self.tk.call(listbox, "configure", "-selectmode", "extended")
        if not self._multi_bind_ready:
            tags = self.tk.splitlist(self.tk.call("bindtags", listbox))
            self.tk.call("bindtags", listbox, (self._multi_bindtag, *tags))
            self.tk.call("bind", self._multi_bindtag, "<ButtonRelease-1>",
                         self.register(self._toggle_list_item))
            self._multi_bind_ready = True
        self._sync_listbox()

    def _sync_listbox(self):
        if self._dropdown is None:
            return
        listbox = f"{self._dropdown}.f.l"
        if not self.tk.getboolean(self.tk.call("winfo", "exists", listbox)):
            return
        self.tk.call(listbox, "selection", "clear", 0, "end")
        values = self.tk.splitlist(self.tk.call(listbox, "get", 0, "end"))
        for index, value in enumerate(values):
            if value in self._selected_tags:
                self.tk.call(listbox, "selection", "set", index)

    def _sync_from_listbox(self):
        if self._dropdown is None:
            return
        listbox = f"{self._dropdown}.f.l"
        if not self.tk.getboolean(self.tk.call("winfo", "exists", listbox)):
            return
        values = self.tk.splitlist(self.tk.call(listbox, "get", 0, "end"))
        selected = self.tk.splitlist(self.tk.call(listbox, "curselection"))
        if selected:
            self._selected_tags = [values[int(index)] for index in selected]

    def _toggle_list_item(self, event):
        listbox = f"{self._dropdown}.f.l"
        index = int(self.tk.call(listbox, "nearest", event.y))
        values = self.tk.splitlist(self.tk.call(listbox, "get", 0, "end"))
        if not 0 <= index < len(values):
            return "break"
        value = values[index]
        if value in self._selected_tags:
            self._selected_tags.remove(value)
        else:
            self._selected_tags.append(value)
        self.set(self._selected_tags)
        self.event_generate("<<MultiComboboxSelected>>")
        return "break"


class TagEditor(ttk.Frame):
    """标签随窗口宽度换行，输入回车或失焦时提交。"""

    def __init__(self, parent, tags, protected_tags, add_tag, remove_tag):
        super().__init__(parent)
        self.protected_tags = protected_tags
        self.add_tag, self.remove_tag = add_tag, remove_tag
        self.chips = {}
        self.editing = False
        self.add_button = ttk.Button(self, text="+ 新增标签", style="TagAdd.TButton", command=self.show_input)
        self.entry = ttk.Entry(self, width=12)
        self.entry.bind("<Return>", self.finish_input)
        self.entry.bind("<FocusOut>", self.finish_input)
        self.entry.bind("<Escape>", lambda _: self.cancel_input())
        self.bind("<Configure>", self.layout_tags)
        self.bind("<Map>", self.layout_tags, add="+")
        self.configure(height=self.add_button.winfo_reqheight())
        self.set_tags(tags)

    def set_tags(self, tags):
        for tag in self.chips.keys() - set(tags):
            self.chips.pop(tag).destroy()
        for tag in tags:
            if tag in self.chips:
                continue
            chip = self.chips[tag] = ttk.Frame(self, style="Tag.TFrame", padding=(8, 3))
            if tag not in self.protected_tags:
                ttk.Button(chip, text="×", style="TagClose.TButton", command=lambda tag=tag: self.remove_tag(tag)).pack(
                    side="right", padx=(4, 0))
            ttk.Label(chip, text=tag, style="Tag.TLabel", wraplength=420).pack(side="left")
        self.after_idle(self.layout_tags)

    def layout_tags(self, _=None):
        if not self.winfo_viewable():
            return
        width = self.winfo_width()
        if width <= 1:
            return
        editor = self.entry if self.editing else self.add_button
        controls = (*self.chips.values(), self.add_button, self.entry)
        item_width = min(width, max(widget.winfo_reqwidth() for widget in controls))
        item_height = max(widget.winfo_reqheight() for widget in controls)
        x = y = 0
        for widget in (*self.chips.values(), editor):
            if x and x + item_width > width:
                x, y = 0, y + item_height + 6
            widget.place(x=x, y=y, width=item_width, height=item_height)
            x += item_width + 8
        height = y + item_height
        if int(self.cget("height")) != height:
            self.configure(height=height)

    def show_input(self):
        self.editing = True
        self.add_button.place_forget()
        self.layout_tags()
        self.entry.focus_set()

    def cancel_input(self):
        self.editing = False
        self.entry.place_forget()
        self.entry.delete(0, "end")
        self.layout_tags()
        return "break"

    def finish_input(self, _):
        if self.editing:
            tag = self.entry.get().strip()
            self.cancel_input()
            if tag:
                self.add_tag(tag)
        return "break"


def _button_image(root, fill, outline):
    """九宫格缩放的小圆角背景，沿用 ttk 按钮的键盘、焦点与禁用行为。"""
    image = tk.PhotoImage(master=root, width=16, height=16)
    insets = (3, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 3)
    for y, inset in enumerate(insets):
        image.put(outline, to=(inset, y, 16 - inset, y + 1))
        if 0 < y < 15:
            inner = max(1, insets[y - 1], inset + 1 if inset else 1, insets[y + 1])
            image.put(fill, to=(inner, y, 16 - inner, y + 1))
    return image


def _button_style(root, style, name, states):
    images = [_button_image(root, fill, border) for fill, border in states]
    root._element_button_images.extend(images)
    element = name + ".rounded"
    style.element_create(element, "image", images[0], ("disabled", images[4]),
                         ("pressed", images[2]), ("active", images[1]), ("focus", images[3]),
                         border=5, sticky="nsew")
    style.layout(name, [(element, {"sticky": "nsew", "children": [
        ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})
    ]})])


def style_native_dropdown(widget):
    listbox = f"{widget}.popdown.f.l"
    if widget.tk.getboolean(widget.tk.call("winfo", "exists", listbox)):
        widget.tk.call(listbox, "configure", "-background", colors.MENU_BG,
                       "-foreground", colors.TEXT, "-selectbackground", colors.MENU_SELECTED,
                       "-selectforeground", colors.TEXT, "-font", FONT)


def apply_theme(root, stock_row_height, skin=DEFAULT_SKIN):
    if getattr(root, "_ashare_skin", None) == skin:
        return
    previous = kit.theming.current_palette()
    palette = _LIGHT_SKIN if skin == "light" else _DARK_SKIN
    kit.set_appearance_mode(skin)
    kit.theming.apply_palette(palette, root=root, shade=False)
    for name, token in _COLOR_ROLES.items():
        setattr(colors, name, getattr(tokens, token))
    for name, value in _CONTROL_COLORS[skin].items():
        setattr(colors, name, value)
    root._ashare_skin = skin
    if isinstance(root, kit.App):
        kit.set_titlebar_dark(root, skin == "dark")
    _style_native(root, stock_row_height, skin)
    replacements = {value: palette[name] for name, value in previous.items() if value != palette[name]}
    _repaint_native(root, replacements)


def _repaint_native(widget, replacements):
    # Ttk gets its palette from the theme. Update overrides, Canvas chrome and native dialogs too.
    if isinstance(widget, (DesktopTabs, ThemedOptionMenu)):
        widget.apply_skin()
    elif not isinstance(widget, (kit.CTkBaseClass, kit.CTk, kit.CTkToplevel)):
        options = set(widget.keys())
        color_keys = ("background", "foreground", "activebackground", "activeforeground",
                      "disabledforeground", "highlightbackground", "highlightcolor", "selectcolor",
                      "insertbackground", "selectbackground", "selectforeground")
        updates = {}
        for key in options.intersection(color_keys):
            replacement = replacements.get(str(widget.cget(key)))
            if replacement is not None:
                updates[key] = replacement
        if updates:
            widget.configure(**updates)
        if isinstance(widget, ElementCheckbutton):
            widget._images = checkbox_images(widget._root(), with_text=bool(widget.cget("text")))
            widget._refresh()
        if isinstance(widget, ttk.Combobox):
            style_native_dropdown(widget)
        if isinstance(widget, tk.Text):
            for tag, foreground in (("up", colors.DANGER), ("down", colors.SUCCESS)):
                if tag in widget.tag_names():
                    widget.tag_configure(tag, foreground=foreground)
    for child in widget.winfo_children():
        _repaint_native(child, replacements)


def _style_native(root, stock_row_height, skin):
    if isinstance(root, kit.App):
        root.configure(fg_color=colors.BG)
    else:
        root.configure(bg=colors.BG)
    style = ttk.Style(root)
    theme_name = f"ashare-{skin}"
    known = theme_name in style.theme_names()
    if not known:
        style.theme_create(theme_name, parent="clam")
    style.theme_use(theme_name)
    root.option_add("*TCombobox*Listbox.background", colors.MENU_BG)
    root.option_add("*TCombobox*Listbox.foreground", colors.TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", colors.MENU_SELECTED)
    root.option_add("*TCombobox*Listbox.selectForeground", colors.TEXT)
    root.option_add("*TCombobox*Listbox.font", FONT)
    if known:
        return
    if not hasattr(root, "_element_button_images"):
        root._element_button_images = []
    style.configure(".", font=FONT, background=colors.SURFACE, foreground=colors.REGULAR,
                    bordercolor=colors.BORDER, lightcolor=colors.SURFACE, darkcolor=colors.SURFACE, troughcolor=colors.BG)
    style.configure("TFrame", background=colors.SURFACE)
    style.configure("Page.TFrame", background=colors.BG)
    style.configure("TLabel", background=colors.SURFACE, foreground=colors.REGULAR)
    style.configure("TLabelframe", background=colors.SURFACE, bordercolor=colors.LINE, relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=colors.SURFACE, foreground=colors.TEXT, font=(*FONT, "bold"))
    if skin == "light":
        button_bg = _SECONDARY_BUTTON_STYLE["fg_color"][0]
        button_hover = _SECONDARY_BUTTON_STYLE["hover_color"][0]
        button_border = _SECONDARY_BUTTON_STYLE["border_color"][0]
        button_text = _SECONDARY_BUTTON_STYLE["text_color"][0]
    else:
        button_bg, button_hover, button_border, button_text = (
            colors.SURFACE, colors.PRIMARY_LIGHT, colors.BORDER, colors.REGULAR)
    _button_style(root, style, "TButton", [(button_bg, button_border), (button_hover, button_border),
                  (button_bg, colors.PRIMARY_HOVER), (button_hover, colors.PRIMARY), (button_bg, colors.LINE)])
    accent_disabled = button_bg if skin == "light" else tokens.COLOR_SOFT
    _button_style(root, style, "Accent.TButton", [(colors.PRIMARY, colors.PRIMARY), (colors.PRIMARY_HOVER, colors.PRIMARY_HOVER),
                  (colors.PRIMARY_HOVER, colors.PRIMARY_HOVER), (colors.PRIMARY_HOVER, colors.PRIMARY), (accent_disabled, accent_disabled)])
    _button_style(root, style, "Danger.TButton", [(tokens.COLOR_DANGER_SOFT, colors.DANGER), (tokens.COLOR_DANGER_SOFT_HOVER, tokens.COLOR_DANGER_SOFT_HOVER),
                  (tokens.COLOR_DANGER_SOFT, tokens.COLOR_DANGER_SOFT), (tokens.COLOR_DANGER_SOFT_HOVER, colors.DANGER), (tokens.COLOR_DANGER_SOFT, tokens.COLOR_DANGER_SOFT)])
    style.configure("TButton", padding=(16, 8), foreground=button_text, background=button_bg, anchor="center")
    style.map("TButton", foreground=[("disabled", colors.DISABLED), ("pressed", colors.TEXT),
                                      ("active", colors.TEXT), ("focus", colors.TEXT)])
    style.configure("Accent.TButton", background=colors.PRIMARY, foreground=colors.ON_ACCENT)
    style.map("Accent.TButton", foreground=[("disabled", colors.DISABLED), ("!disabled", colors.ON_ACCENT)])
    style.configure("Danger.TButton", background=tokens.COLOR_DANGER_SOFT, foreground=colors.DANGER)
    style.map("Danger.TButton", foreground=[("disabled", colors.DISABLED), ("!disabled", colors.DANGER)])
    style.configure("Compact.Danger.TButton", padding=(8, 3), width=0)
    style.configure("Compact.Accent.TButton", padding=(8, 3), width=0)
    tag_button_bg = button_bg if skin == "light" else colors.PRIMARY_LIGHT
    _button_style(root, style, "TagClose.TButton", [(tag_button_bg, tag_button_bg), (colors.PRIMARY, colors.PRIMARY),
                  (colors.PRIMARY_HOVER, colors.PRIMARY_HOVER), (colors.PRIMARY, colors.PRIMARY), (tag_button_bg, tag_button_bg)])
    style.configure("TagClose.TButton", padding=(3, 0), width=0)
    style.map("TagClose.TButton", foreground=[("active", colors.ON_ACCENT), ("focus", colors.ON_ACCENT), ("!disabled", colors.TEXT)])
    style.configure("TagAdd.TButton", padding=(8, 4), width=0,
                    background=button_bg, foreground=button_text)
    style.map("TagAdd.TButton", background=[("active", button_hover), ("pressed", button_hover)],
              foreground=[("disabled", colors.DISABLED), ("!disabled", button_text)])
    style.configure("Tag.TFrame", background=colors.PRIMARY_LIGHT, borderwidth=1, relief="solid", bordercolor=colors.LINE,
                    lightcolor=colors.LINE, darkcolor=colors.LINE)
    style.configure("Tag.TLabel", background=colors.PRIMARY_LIGHT, foreground=colors.TEXT)
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(name, fieldbackground=colors.INPUT, foreground=colors.TEXT, insertcolor=colors.TEXT,
                        bordercolor=colors.BORDER, lightcolor=colors.SURFACE, darkcolor=colors.SURFACE, borderwidth=1,
                        selectbackground=colors.PRIMARY, selectforeground=colors.ON_ACCENT, padding=(8, 5), arrowcolor=colors.MUTED)
        style.map(name, fieldbackground=[("disabled", colors.BG), ("readonly", colors.INPUT)],
                  foreground=[("disabled", colors.DISABLED)], bordercolor=[("focus", colors.PRIMARY), ("active", colors.DISABLED)],
                  lightcolor=[("focus", colors.PRIMARY)], darkcolor=[("focus", colors.PRIMARY)])
    style.configure("Tag.TCombobox", padding=(8, 3))
    style.configure("Treeview", rowheight=29, font=FONT, background=colors.SURFACE, fieldbackground=colors.SURFACE,
                    foreground=colors.REGULAR, borderwidth=1, bordercolor=colors.BORDER, lightcolor=colors.BORDER, darkcolor=colors.BORDER,
                    relief="solid")
    style.map("Treeview", background=[("selected", colors.PRIMARY_LIGHT)], foreground=[("selected", colors.TEXT)])
    style.configure("Stocks.Treeview", rowheight=stock_row_height)
    style.configure("Treeview.Heading", background=colors.BG, foreground=colors.REGULAR,
                    font=(*FONT, "bold"), padding=5, relief="flat", bordercolor=colors.LINE)
    style.map("Treeview.Heading", background=[("active", colors.PRIMARY_LIGHT)], foreground=[("active", colors.TEXT)])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=tokens.COLOR_SCROLLBAR, troughcolor=colors.BG, bordercolor=colors.BG,
                        arrowcolor=colors.MUTED, lightcolor=colors.BG, darkcolor=colors.BG, gripcount=0, arrowsize=12)
        style.map(name, background=[("active", tokens.COLOR_SCROLLBAR_HOVER), ("pressed", colors.MUTED)])


class _StringDialog(simpledialog.Dialog):
    def __init__(self, parent, title, message, initialvalue):
        self.message = message
        self.initialvalue = initialvalue
        super().__init__(parent, title)

    def body(self, master):
        self.configure(bg=colors.SURFACE)
        master.configure(bg=colors.SURFACE)
        content = ttk.Frame(master, padding=(15, 12, 15, 4))
        content.pack(fill="both", expand=True)
        ttk.Label(content, text=self.message).pack(anchor="w", pady=(0, 8))
        self.entry = ttk.Entry(content, width=34)
        self.entry.pack(fill="x")
        self.entry.insert(0, self.initialvalue)
        self.entry.selection_range(0, tk.END)
        self.entry.icursor(tk.END)
        return self.entry

    def buttonbox(self):
        footer = ttk.Frame(self, padding=(20, 4, 20, 16))
        footer.pack(fill="x")
        ttk.Button(footer, text="确定", style="Accent.TButton", command=self.ok).pack(side="right")
        ttk.Button(footer, text="取消", command=self.cancel).pack(side="right", padx=(0, 8))
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def apply(self):
        self.result = self.entry.get()


class Dialogs:
    """应用内的 Element 风格模态提示，保持 showinfo/showerror 接口。"""

    def showerror(self, title, message, *, parent):
        return self._show(title, message, parent, colors.DANGER)

    def showinfo(self, title, message, *, parent):
        return self._show(title, message, parent, colors.PRIMARY)

    def askstring(self, title, message, *, parent, initialvalue=""):
        return _StringDialog(parent, title, message, initialvalue).result

    def _show(self, title, message, parent, accent):
        window = tk.Toplevel(parent)
        window.withdraw()
        window.title(title)
        if parent.winfo_viewable():
            window.transient(parent)
        window.configure(bg=colors.SURFACE)
        window.minsize(360, 240)
        header = tk.Frame(window, bg=colors.SURFACE, padx=20, pady=16)
        header.pack(fill="x")
        tk.Label(header, text="●", bg=colors.SURFACE, fg=accent, font=FONT).pack(side="left", padx=(0, 9))
        tk.Label(header, text=title, bg=colors.SURFACE, fg=colors.TEXT,
                 font=("Microsoft YaHei UI", 12, "bold"), anchor="w").pack(side="left")
        tk.Frame(window, bg=colors.LINE, height=1).pack(fill="x")
        body = ttk.Frame(window, padding=(20, 14))
        body.pack(fill="both", expand=True)
        content = tk.Text(body, wrap="word", bg=colors.SURFACE, fg=colors.REGULAR, relief="flat", borderwidth=0,
                          font=FONT, width=54, height=8, selectbackground=colors.PRIMARY_LIGHT,
                          selectforeground=colors.TEXT, takefocus=True)
        content.insert("1.0", str(message))
        content.configure(state="disabled")
        scrollbar = ttk.Scrollbar(body, command=content.yview)
        content.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        content.pack(side="left", fill="both", expand=True)
        footer = ttk.Frame(window, padding=(20, 0, 20, 16))
        footer.pack(fill="x")
        button = ttk.Button(footer, text="确定", style="Accent.TButton", command=window.destroy)
        button.pack(side="right")
        window.bind("<Escape>", lambda _: window.destroy())
        window.bind("<Return>", lambda _: window.destroy())
        window.update_idletasks()
        width = min(window.winfo_reqwidth(), max(360, parent.winfo_screenwidth() - 60))
        height = min(window.winfo_reqheight(), max(240, parent.winfo_screenheight() - 100))
        x = max(0, min(parent.winfo_rootx() + (parent.winfo_width() - width) // 2, parent.winfo_screenwidth() - width))
        y = max(0, min(parent.winfo_rooty() + (parent.winfo_height() - height) // 2, parent.winfo_screenheight() - height - 46))
        window.geometry(f"{width}x{height}+{x}+{y}")
        previous = parent.tk.call("grab", "current", parent._w)
        previous_status = parent.tk.call("grab", "status", previous) if previous else None
        window.deiconify()
        window.grab_set()
        button.focus_set()
        parent.wait_window(window)
        if previous and parent.tk.getboolean(parent.tk.call("winfo", "exists", previous)):
            if previous_status == "global":
                parent.tk.call("grab", "set", "-global", previous)
            else:
                parent.tk.call("grab", "set", previous)
        return "ok"


dialogs = Dialogs()
