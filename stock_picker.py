"""可异步检索的股票输入框，主窗口和编辑窗口共用。"""
import queue
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import ttk

import ctk_kit as kit
from engine import normalize_code
from ui_theme import CONTROL_RADIUS, colors


class StockEntry(kit.CTkEntry):
    """Expose the composite entry as the focused widget like ttk.Entry does."""

    def focus_get(self):
        focused = super().focus_get()
        return self if focused is getattr(self, "_entry", None) else focused


class StockPicker(ttk.Frame):
    def __init__(self, parent, variable, search, context, on_pick, on_submit=None, on_change=None):
        super().__init__(parent)
        self.variable, self.search, self.context = variable, search, context
        self.on_pick, self.on_submit = on_pick, on_submit
        self.on_change = on_change
        self.results, self.popup, self.tree = [], None, None
        self.generation, self.timer, self.future = 0, None, None
        self.request_cancel = None
        self.closed, self.filling = False, False
        self.queue = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="stock-search")
        self.entry = StockEntry(self, textvariable=variable, width=190, height=34,
                                corner_radius=CONTROL_RADIUS)
        self.entry.pack(fill="x", expand=True)
        self.entry.bind("<Down>", lambda _: self.move(1))
        self.entry.bind("<Up>", lambda _: self.move(-1))
        self.entry.bind("<Return>", self.submit)
        self.entry.bind("<Escape>", lambda _: self.dismiss())
        self.entry.bind("<FocusOut>", lambda _: self.hide_later())
        self.entry.bind("<FocusIn>", lambda _: self.show() if self.results else None)
        self.hint = tk.StringVar(value="输入代码 / 拼音首字母")
        self.trace = variable.trace_add("write", self.changed)
        self.bind("<Destroy>", self.destroyed)
        self.poll_timer = self.after(80, self.drain)
        self.focus_timer = None

    def changed(self, *_):
        if self.closed or self.filling:
            return
        self.generation += 1
        if self.on_change:
            self.on_change()
        self.results = []
        self.hide()
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.future:
            self.future.cancel()
        if self.request_cancel:
            self.request_cancel.set()
        query = self.variable.get().strip()
        if query:
            ready = self.search.lookup(query, *self.context())
            if ready is not None:
                self.results, hint = ready
                self.hint.set(hint)
                if self.entry.focus_get() == self.entry:
                    self.show()
            else:
                self.hint.set("正在检索…")
                self.timer = self.after(120, self.request)

    def request(self):
        self.timer = None
        generation, query, context = self.generation, self.variable.get().strip(), self.context()
        if not query or self.closed:
            return
        self.hint.set("正在检索…")
        if self.entry.focus_get() == self.entry:
            self.show()
        search, messages = self.search, self.queue
        cancelled = self.request_cancel = threading.Event()

        def work():
            if cancelled.is_set():
                return
            try:
                results, hint = search.search(query, *context)
            except Exception as error:
                results, hint = [], f"检索失败：{error}；可直接输入六位代码"
            if not cancelled.is_set():
                messages.put((generation, query, context, results, hint))

        self.future = self.pool.submit(work)

    def drain(self):
        if self.closed:
            return
        try:
            while True:
                generation, query, context, results, hint = self.queue.get_nowait()
                if generation != self.generation or query != self.variable.get().strip() or context != self.context():
                    continue
                self.results = results
                self.hint.set(hint)
                if self.entry.focus_get() == self.entry:
                    self.show()
        except queue.Empty:
            pass
        self.poll_timer = self.after(80, self.drain)

    def show(self):
        restore_focus = self.focus_get() == self.entry
        if not self.popup:
            self.popup = tk.Toplevel(self)
            self.popup.withdraw()
            self.popup.overrideredirect(True)
            self.popup.transient(self.winfo_toplevel())
            self.popup.configure(bg=colors.BORDER, padx=1, pady=1)
            self.tree = ttk.Treeview(self.popup, columns=("code", "name", "initials", "market"),
                                     show="headings", selectmode="browse", height=6)
            for column, label, width in (("code", "代码", 90), ("name", "股票名称", 165),
                                         ("initials", "拼音首字母", 110), ("market", "市场", 70)):
                self.tree.heading(column, text=label)
                self.tree.column(column, width=width, stretch=column == "name")
            self.tree.pack(fill="both", expand=True)
            self.tree.bind("<ButtonRelease-1>", self.click)
            self.tree.bind("<Return>", self.submit)
            self.tree.bind("<Escape>", lambda _: self.dismiss())
            self.tree.bind("<FocusOut>", lambda _: self.hide_later())
            ttk.Label(self.popup, textvariable=self.hint, foreground=colors.MUTED, wraplength=480, padding=8).pack(fill="x")
        self.tree.delete(*self.tree.get_children())
        for index, stock in enumerate(self.results):
            self.tree.insert("", "end", iid=str(index), values=(stock.code[2:], stock.name, stock.initials, stock.market))
        self.tree.configure(height=max(1, min(8, len(self.results))))
        if self.results:
            self.tree.selection_set("0")
        self.popup.update_idletasks()
        width, height = 490, self.popup.winfo_reqheight()
        x, y = self.entry.winfo_rootx(), self.entry.winfo_rooty() + self.entry.winfo_height()
        x = min(x, self.winfo_screenwidth() - width - 8)
        if y + height > self.winfo_screenheight() - 45:
            y = self.entry.winfo_rooty() - height
        self.popup.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        self.popup.deiconify()
        self.popup.lift()
        if restore_focus:
            # Windows 首次显示无标题候选窗口会激活它；还原刚才的输入焦点。
            self.entry.focus_force()
            self.popup.lift()

    def hide(self):
        if self.popup:
            self.popup.withdraw()

    def dismiss(self):
        self.generation += 1
        self.results = []
        if self.request_cancel:
            self.request_cancel.set()
        if self.future:
            self.future.cancel()
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.hide()
        return "break"

    def hide_later(self):
        if self.focus_timer:
            self.after_cancel(self.focus_timer)

        def check():
            self.focus_timer = None
            if self.focus_get() not in (self.entry, self.tree):
                self.hide()

        self.focus_timer = self.after(80, check)

    def move(self, delta):
        if not self.results:
            return "break"
        if not self.popup or self.popup.state() == "withdrawn":
            self.show()
        selected = self.tree.selection()
        index = int(selected[0]) if selected else 0
        index = max(0, min(len(self.results) - 1, index + delta))
        self.tree.selection_set(str(index))
        self.tree.see(str(index))
        return "break"

    def choose(self, index):
        stock = self.results[index]
        self.filling = True
        try:
            self.variable.set(stock.code)
        finally:
            self.filling = False
        self.generation += 1
        self.hide()
        self.results = []
        self.on_pick(stock)
        self.entry.focus_force()

    def click(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.choose(int(row))

    def submit(self, _=None):
        if self.results and self.popup and self.popup.state() != "withdrawn":
            selected = self.tree.selection()
            if selected:
                self.choose(int(selected[0]))
        elif self.timer or (self.future and not self.future.done()) or not self.queue.empty():
            try:
                normalize_code(self.variable.get())
            except ValueError:
                self.hint.set("正在检索，请稍候选择候选股票")
                return "break"
        if self.on_submit:
            self.on_submit()
        return "break"

    def destroyed(self, event):
        if event.widget != self or self.closed:
            return
        self.closed = True
        if self.request_cancel:
            self.request_cancel.set()
        # 解除变量回调及业务回调的引用环，Tk 变量应由界面线程释放。
        self.variable.trace_remove("write", self.trace)
        self.context = self.on_pick = self.on_submit = self.on_change = None
        # The picker and its child widgets reference each other. Release Tcl
        # variables here, before another thread can collect that Python cycle.
        self.variable = self.hint = None
        for timer in (self.timer, self.poll_timer, self.focus_timer):
            if timer:
                self.after_cancel(timer)
        self.pool.shutdown(wait=False, cancel_futures=True)
