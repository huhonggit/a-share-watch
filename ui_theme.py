"""Element 风格的桌面组件：浅色卡片、蓝色主按钮及统一提示框。"""
import tkinter as tk
from tkinter import simpledialog, ttk

BG = "#f5f7fa"
WHITE = "#ffffff"
PRIMARY = "#409eff"
PRIMARY_HOVER = "#66b1ff"
PRIMARY_PRESSED = "#3a8ee6"
PRIMARY_LIGHT = "#ecf5ff"
TEXT = "#303133"
REGULAR = "#606266"
MUTED = "#909399"
DISABLED = "#c0c4cc"
BORDER = "#dcdfe6"
LINE = "#ebeef5"
SUCCESS = "#67c23a"
WARNING = "#e6a23c"
DANGER = "#f56c6c"
FONT = ("Microsoft YaHei UI", 10)


def checkbox_images(root, *, with_text=False):
    """按 Tk 当前 DPI 绘制透明背景的方框，有文字时保留间距。"""
    if not hasattr(root, "_element_checkbox_images"):
        root._element_checkbox_images = {}
    cache = root._element_checkbox_images
    if with_text in cache:
        return cache[with_text]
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
        fill = BG if disabled else PRIMARY if selected else WHITE
        border = BORDER if disabled or state == "off" else PRIMARY
        ink = DISABLED if disabled else WHITE
        image = tk.PhotoImage(master=root, width=size + gap, height=size)
        for row in range(size):
            colors = []
            for column in range(size):
                x, y = (column + .5) * 14 / size, (row + .5) * 14 / size

                def inside(inset):
                    radius = max(0, 2 - inset)
                    cx, cy = min(12, max(2, x)), min(12, max(2, y))
                    return (inset <= x <= 14 - inset and inset <= y <= 14 - inset
                            and (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2)

                if not inside(0):
                    continue
                if not colors:
                    left = column
                color = fill if inside(1) else border
                if selected and inside(1):
                    if mark == "mixed" and 3 <= x <= 11 and 6 <= y <= 8:
                        color = ink
                    elif mark == "on" and (near_segment(x, y, (3.5, 7), (6, 9.5))
                                            or near_segment(x, y, (6, 9.5), (10.5, 4.5))):
                        color = ink
                colors.append(color)
            if colors:
                image.put("{" + " ".join(colors) + "}", to=(left, row))
        images[state] = image
    cache[with_text] = images
    return images


class ElementCheckbutton(tk.Checkbutton):
    """保留原生变量、点击和键盘切换，用图像呈现蓝色勾选及半选状态。"""

    def __init__(self, parent, *, text, variable, command):
        self._ready, self._hover = False, False
        self._variable = variable
        super().__init__(parent, text=text, variable=variable, command=command,
                         indicatoron=False, compound="left", onvalue=True, offvalue=False,
                         tristatevalue=-1, selectcolor=WHITE, bg=WHITE, fg=REGULAR,
                         activebackground=WHITE, activeforeground=PRIMARY, disabledforeground=DISABLED,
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
                          fg=DISABLED if disabled else PRIMARY if selected else REGULAR,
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
        width = self.winfo_width()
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
        self.configure(height=y + item_height)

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


def apply_theme(root, stock_row_height):
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    root._element_button_images = []
    style.configure(".", font=FONT, background=WHITE, foreground=REGULAR,
                    bordercolor=BORDER, lightcolor=WHITE, darkcolor=WHITE, troughcolor=BG)
    style.configure("TFrame", background=WHITE)
    style.configure("Page.TFrame", background=BG)
    style.configure("TLabel", background=WHITE, foreground=REGULAR)
    style.configure("TLabelframe", background=WHITE, bordercolor=LINE, relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=WHITE, foreground=TEXT, font=(*FONT, "bold"))
    _button_style(root, style, "TButton", [(WHITE, BORDER), (PRIMARY_LIGHT, "#c6e2ff"),
                  (WHITE, PRIMARY_PRESSED), (PRIMARY_LIGHT, PRIMARY), (WHITE, LINE)])
    _button_style(root, style, "Accent.TButton", [(PRIMARY, PRIMARY), (PRIMARY_HOVER, PRIMARY_HOVER),
                  (PRIMARY_PRESSED, PRIMARY_PRESSED), (PRIMARY_HOVER, PRIMARY), ("#a0cfff", "#a0cfff")])
    _button_style(root, style, "Danger.TButton", [(DANGER, DANGER), ("#f78989", "#f78989"),
                  ("#dd6161", "#dd6161"), ("#f78989", DANGER), ("#fab6b6", "#fab6b6")])
    style.configure("TButton", padding=(16, 8), foreground=REGULAR, background=WHITE, anchor="center")
    style.map("TButton", foreground=[("disabled", DISABLED), ("pressed", PRIMARY_PRESSED),
                                      ("active", PRIMARY), ("focus", PRIMARY)])
    style.configure("Accent.TButton", background=PRIMARY, foreground=WHITE)
    style.map("Accent.TButton", foreground=[("disabled", WHITE), ("!disabled", WHITE)])
    style.configure("Danger.TButton", background=DANGER, foreground=WHITE)
    style.map("Danger.TButton", foreground=[("disabled", WHITE), ("!disabled", WHITE)])
    style.configure("Compact.Danger.TButton", padding=(8, 3), width=0)
    style.configure("Compact.Accent.TButton", padding=(8, 3), width=0)
    _button_style(root, style, "TagClose.TButton", [(PRIMARY_LIGHT, PRIMARY_LIGHT), (PRIMARY, PRIMARY),
                  (PRIMARY_PRESSED, PRIMARY_PRESSED), (PRIMARY, PRIMARY), (PRIMARY_LIGHT, PRIMARY_LIGHT)])
    style.configure("TagClose.TButton", padding=(3, 0), width=0)
    style.map("TagClose.TButton", foreground=[("active", WHITE), ("focus", WHITE), ("!disabled", PRIMARY)])
    style.configure("TagAdd.TButton", padding=(8, 4), width=0)
    style.configure("Tag.TFrame", background=PRIMARY_LIGHT, borderwidth=1, relief="solid", bordercolor="#d9ecff",
                    lightcolor="#d9ecff", darkcolor="#d9ecff")
    style.configure("Tag.TLabel", background=PRIMARY_LIGHT, foreground=PRIMARY)
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(name, fieldbackground=WHITE, foreground=REGULAR, insertcolor=TEXT,
                        bordercolor=BORDER, lightcolor=WHITE, darkcolor=WHITE, borderwidth=1,
                        selectbackground=PRIMARY, selectforeground=WHITE, padding=(8, 5), arrowcolor=MUTED)
        style.map(name, fieldbackground=[("disabled", BG), ("readonly", WHITE)],
                  foreground=[("disabled", DISABLED)], bordercolor=[("focus", PRIMARY), ("active", DISABLED)],
                  lightcolor=[("focus", PRIMARY)], darkcolor=[("focus", PRIMARY)])
    style.configure("Tag.TCombobox", padding=(8, 3))
    style.configure("Treeview", rowheight=29, font=FONT, background=WHITE, fieldbackground=WHITE,
                    foreground=REGULAR, borderwidth=1, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    relief="solid")
    style.map("Treeview", background=[("selected", PRIMARY_LIGHT)], foreground=[("selected", TEXT)])
    style.configure("Stocks.Treeview", rowheight=stock_row_height)
    style.configure("Treeview.Heading", background=BG, foreground=REGULAR,
                    font=(*FONT, "bold"), padding=5, relief="flat", bordercolor=LINE)
    style.map("Treeview.Heading", background=[("active", PRIMARY_LIGHT)], foreground=[("active", PRIMARY)])
    # 每个标签使用独立边框，选中和悬停时也保持可见。
    style.configure("Card.TNotebook", background=BG, borderwidth=1, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, tabmargins=(0, 0, 0, 0))
    image = tk.PhotoImage(master=root, width=3, height=3)
    image.put(BORDER, to=(0, 0, 3, 3))
    image.put(BG, (1, 1))
    root._card_tab_image = image
    style.element_create("Card.Notebook.tab", "image", image, border=1, sticky="nsew")
    tab_layout = style.layout("TNotebook.Tab")
    style.layout("Card.TNotebook.Tab", [("Card.Notebook.tab", tab_layout[0][1])])
    style.configure("Card.TNotebook.Tab", foreground=MUTED)
    # Clam 自带选中状态的内边距，显式统一两种状态。
    style.map("Card.TNotebook.Tab", padding=[("selected", (20, 9)), ("!selected", (20, 9))],
              foreground=[("selected", PRIMARY)])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=BORDER, troughcolor=BG, bordercolor=BG,
                        arrowcolor=MUTED, lightcolor=BG, darkcolor=BG, gripcount=0, arrowsize=12)
        style.map(name, background=[("active", DISABLED), ("pressed", MUTED)])
    root.option_add("*TCombobox*Listbox.background", WHITE)
    root.option_add("*TCombobox*Listbox.foreground", REGULAR)
    root.option_add("*TCombobox*Listbox.selectBackground", PRIMARY_LIGHT)
    root.option_add("*TCombobox*Listbox.selectForeground", PRIMARY)


class _StringDialog(simpledialog.Dialog):
    def __init__(self, parent, title, message, initialvalue):
        self.message = message
        self.initialvalue = initialvalue
        super().__init__(parent, title)

    def body(self, master):
        self.configure(bg=WHITE)
        master.configure(bg=WHITE)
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
        return self._show(title, message, parent, DANGER)

    def showinfo(self, title, message, *, parent):
        return self._show(title, message, parent, PRIMARY)

    def askstring(self, title, message, *, parent, initialvalue=""):
        return _StringDialog(parent, title, message, initialvalue).result

    def _show(self, title, message, parent, accent):
        window = tk.Toplevel(parent)
        window.withdraw()
        window.title(title)
        if parent.winfo_viewable():
            window.transient(parent)
        window.configure(bg=WHITE)
        window.minsize(360, 240)
        header = tk.Frame(window, bg=WHITE, padx=20, pady=16)
        header.pack(fill="x")
        tk.Label(header, text="●", bg=WHITE, fg=accent, font=FONT).pack(side="left", padx=(0, 9))
        tk.Label(header, text=title, bg=WHITE, fg=TEXT,
                 font=("Microsoft YaHei UI", 12, "bold"), anchor="w").pack(side="left")
        tk.Frame(window, bg=LINE, height=1).pack(fill="x")
        body = ttk.Frame(window, padding=(20, 14))
        body.pack(fill="both", expand=True)
        content = tk.Text(body, wrap="word", bg=WHITE, fg=REGULAR, relief="flat", borderwidth=0,
                          font=FONT, width=54, height=8, selectbackground=PRIMARY_LIGHT,
                          selectforeground=TEXT, takefocus=True)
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
