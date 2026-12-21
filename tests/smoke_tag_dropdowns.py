"""Exercise real Tk tag popdowns across scrolling, refresh, and tab changes."""
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from smoke_sources import pump
from ui_theme import colors


def click(widget, x, y):
    widget.event_generate("<ButtonPress-1>", x=x, y=y)
    widget.event_generate("<ButtonRelease-1>", x=x, y=y)


def popup_open(combo):
    menu = f"{combo}.popdown"
    return (combo.tk.getboolean(combo.tk.call("winfo", "exists", menu))
            and combo.tk.getboolean(combo.tk.call("winfo", "ismapped", menu)))


def popup_ready(combo):
    return popup_open(combo) and str(combo.tk.call("grab", "current", combo)) == f"{combo}.popdown"


def select_tag(combo, index):
    widget = f"{combo}.popdown.f.l"
    combo.tk.call(widget, "selection", "clear", 0, "end")
    combo.tk.call(widget, "selection", "set", index)
    combo.tk.call("ttk::combobox::LBSelected", widget)


def check_tag_palette(combo):
    listbox = f"{combo}.popdown.f.l"
    for option, color in (("-background", colors.MENU_BG), ("-foreground", colors.TEXT),
                          ("-selectbackground", colors.MENU_SELECTED), ("-selectforeground", colors.TEXT)):
        assert combo.tk.call(listbox, "cget", option) == color


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        stocks = [{"code": f"sh{600000 + number}", "name": f"测试{number}"} for number in range(25)]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stock_rows=60, sound=False, native=False, stocks=stocks))
        root = create_desktop_window()
        errors = []
        root.report_callback_exception = lambda _, error, __: errors.append(error)
        root.tk.createcommand("bgerror", lambda _message: errors.append(root.tk.getvar("errorInfo")))
        app = App(root, directory, auto_start=False)
        try:
            root.geometry(f"{root.minsize()[0]}x{root.minsize()[1]}")
            root.focus_force()
            tree, signal = app.stocks, app.signal_table
            code = stocks[0]["code"]
            pump(root, tree.winfo_viewable)
            assert "stock_rows" not in app.config
            scrollbars = [widget for parent in (app.watch_tab, tree.master)
                          for widget in parent.winfo_children() if isinstance(widget, ttk.Scrollbar)]
            assert [str(widget.cget("orient")) for widget in scrollbars] == ["horizontal"]
            width, height = root.minsize()
            small_table_height = tree.winfo_height()
            larger = min(height + 120, root.maxsize()[1])
            root.geometry(f"{width}x{larger}")
            root.update()
            assert abs(tree.winfo_height() - small_table_height - (larger - height)) <= 2
            root.geometry(f"{width}x{height}")
            root.update()
            assert tree.yview()[1] < 1 and app.start_button.winfo_viewable()
            tree.event_generate("<MouseWheel>", delta=-120, x=4, y=tree.winfo_height() // 2)
            pump(root, lambda: tree.yview()[0] > 0)
            tree.yview_moveto(0)

            def no_grab():
                return not root.tk.call("grab", "current", root)

            def open_stock_tag():
                pump(root, lambda: code in tree.tag_selects and tree.tag_selects[code].winfo_viewable())
                # Allow native focus and placement events from the previous scroll to settle.
                root.update()
                combo = tree.tag_selects[code]
                click(combo, combo.winfo_width() // 2, combo.winfo_height() // 2)
                pump(root, lambda: popup_ready(combo))
                check_tag_palette(combo)
                return combo

            def open_signal_tag(key):
                root.update()
                left, top, right, bottom = signal.actions[key, "tag"]
                click(signal, int((left + right) / 2), int((top + bottom) / 2 - signal.canvasy(0)))
                pump(root, lambda: popup_ready(signal.tag_select))
                check_tag_palette(signal.tag_select)
                assert signal.tag_key == key

            stock = open_stock_tag()
            tree.set(code, "price", "12.30")
            tree.set_quote_color(code, 12.30, 12.00)
            root.update()
            assert popup_open(stock), "刷新行情时标签下拉应保持打开"
            tree.yview_moveto(1)
            pump(root, lambda: not popup_open(stock) and no_grab())
            tree.yview_moveto(0)

            stock = open_stock_tag()
            select_tag(stock, 1)
            pump(root, lambda: tree.set(code, "tag") == "抓板" and no_grab())
            stock = open_stock_tag()
            app.tabs.set("信号")
            pump(root, lambda: signal.winfo_viewable() and not popup_open(stock) and no_grab())
            open_signal_tag("moneybag")
            select_tag(signal.tag_select, 1)
            pump(root, lambda: app.config["signal_tags"].get("moneybag") == "抓板" and no_grab())
            app.tabs.set("设置")
            root.update()
            app.skin_select.set("深色")
            app.change_skin("深色")
            root.update()
            app.tabs.set("信号")

            open_signal_tag("moneybag")
            signal.yview_moveto(1)
            pump(root, lambda: not popup_open(signal.tag_select) and no_grab())
            signal.yview_moveto(0)
            root.update()
            open_signal_tag("moneybag")
            app.tabs.set("盯盘设置")
            pump(root, lambda: not popup_open(signal.tag_select) and no_grab())
            stock = open_stock_tag()
            select_tag(stock, 0)
            pump(root, lambda: tree.set(code, "tag") == "普通" and no_grab())

            root.grab_set()
            try:
                stock = open_stock_tag()
                stock.close_dropdown()
                pump(root, lambda: str(root.tk.call("grab", "current", root)) == str(root))
            finally:
                root.grab_release()
            assert not errors, errors
        finally:
            app.close()
    print("TAG DROPDOWNS SMOKE PASSED")


if __name__ == "__main__":
    smoke()
