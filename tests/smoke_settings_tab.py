"""Verify that the separate desktop settings tab keeps its controls functional."""
import ctypes
import json
import sys
import tempfile
import time
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import ctk_kit as kit
from ctk_kit import Card, CTkButton

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, POPUP_POSITIONS, create_desktop_window, display_monitors
from engine import atomic_json
from smoke_sources import pump
from smoke_tag_dropdowns import popup_ready
from ui_theme import CONTROL_RADIUS, colors


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def check_tab_skin(app):
    strip = app.tabs._segmented_button
    assert strip.winfo_x() < 30 and strip.winfo_width() < app.tabs.winfo_width() * .75
    for name, button in strip._buttons_dict.items():
        selected = name == app.tabs.get()
        assert button.cget("text_color") == (colors.ON_ACCENT if selected else colors.TAB_TEXT)
        assert button.cget("fg_color") == (colors.TAB_SELECTED if selected else colors.TAB_BG)


def check_light_buttons(app):
    light_fill = {"#ffffff", "#fefeff", "#fcfdff"}
    watch = {widget.cget("text") for widget in descendants(app.watch_tab)
             if isinstance(widget, CTkButton)}
    settings = {widget.cget("text"): widget for widget in descendants(app.settings_tab)
                if isinstance(widget, CTkButton)}
    assert "打开数据目录" not in watch
    assert settings["打开数据目录"].winfo_viewable()
    for button in (*[widget for widget in descendants(app.watch_tab) if isinstance(widget, CTkButton)],
                   *settings.values()):
        fill = button.cget("fg_color")
        fills = set(fill) if isinstance(fill, (tuple, list)) else {fill}
        assert not fills.intersection(light_fill), button.cget("text")


def check_settings_scroll(root, app):
    canvas = app.settings_canvas
    scrollbar = next(child for child in app.tabs.winfo_children() if isinstance(child, ttk.Scrollbar))
    assert canvas.yview()[1] < 1 and scrollbar.winfo_ismapped()
    canvas.event_generate("<MouseWheel>", delta=-120)
    root.update()
    assert canvas.yview()[0] > 0 and not app.stocks.winfo_ismapped()

    geometry = root.geometry()
    width, height = root.maxsize()
    root.geometry(f"{width}x{height}")
    root.update()
    if canvas.bbox("all")[3] <= canvas.winfo_height():
        assert not scrollbar.winfo_ismapped()
        assert canvas.yview() == (0.0, 1.0) and canvas.canvasy(0) == 0
        with patch.object(canvas, "yview_scroll", wraps=canvas.yview_scroll) as scroll:
            for delta in (-120, 120):
                canvas.event_generate("<MouseWheel>", delta=delta)
            root.update()
            scroll.assert_not_called()

    root.geometry(geometry)
    root.update()
    assert scrollbar.winfo_ismapped() and canvas.yview()[1] < 1


def check_hidden_settings_survives_scaling(root, app):
    app.tabs.set("盯盘设置")
    root.update()
    events = []
    app.settings_canvas.bind("<Configure>", lambda _: events.append(time.monotonic()), add="+")
    tracker = kit.ctk.ScalingTracker
    widget_scale, window_scale = tracker.widget_scaling, tracker.window_scaling
    try:
        kit.ctk.set_widget_scaling(1.25)
        kit.ctk.set_window_scaling(1.25)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            root.update()
        assert len(events) < 40, f"隐藏设置页反复触发布局：{len(events)}"
        assert not app.settings_canvas.winfo_viewable()
    finally:
        kit.ctk.set_widget_scaling(widget_scale)
        kit.ctk.set_window_scaling(window_scale)
        root.update()


def check_page_edges(root, app):
    def edges(widget):
        left = widget.winfo_rootx()
        return left, left + widget.winfo_width()

    header = app.run_label.master.master
    expected = edges(header)
    assert expected[0] - root.winfo_rootx() == root.winfo_rootx() + root.winfo_width() - expected[1]
    assert edges(app.tabs._segmented_button)[0] == expected[0]
    assert app.tabs.cget("bg_color") == app.tabs.cget("fg_color") == colors.BG
    assert ttk.Style(root).lookup(app.page_area.cget("style"), "background") == colors.BG
    previous = app.tabs.get()
    for tab, page in (("盯盘设置", app.watch_tab), ("信号", app.signals_tab),
                      ("日志", app.records_tab), ("设置", app.settings_tab)):
        app.tabs.set(tab)
        root.update()
        cards = [widget for widget in descendants(page) if isinstance(widget, Card)]
        assert cards
        assert edges(page) == expected
        for card in cards:
            assert edges(card) == expected
            assert card.cget("corner_radius") == header.cget("corner_radius")
    app.tabs.set(previous)
    root.update()


def check_option_rows(root, menu, values):
    root.focus_force()
    root.update()
    menu.open_menu()
    pump(root, lambda: menu._popup is not None and menu._popup.winfo_viewable())
    assert menu.cget("corner_radius") == CONTROL_RADIUS
    assert menu._popup_body.cget("corner_radius") == CONTROL_RADIUS
    assert menu._popup_body.cget("fg_color") == menu._listing.canvas.cget("bg") == colors.MENU_BG
    rows = {row.cget("text"): row for row in menu._listing.inner.winfo_children()}
    assert tuple(rows) == tuple(values)
    for name, row in rows.items():
        assert row.cget("fg_color") == (colors.MENU_SELECTED if name == menu.get() else "transparent")
        assert row.cget("hover_color") == colors.MENU_HOVER
        assert row.cget("text_color") == colors.TEXT
    return rows


def check_popup_positions(root, app):
    monitor = next((item for item in display_monitors() if item.primary), None)
    left, top, right, bottom = (monitor.work_area if monitor else
                                (0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 46))
    for position in POPUP_POSITIONS:
        rows = check_option_rows(root, app.popup_position_select, POPUP_POSITIONS)
        rows[position].invoke()
        assert json.loads(app.config_path.read_text(encoding="utf-8"))["popup_position"] == position
        app.test_popup()
        pump(root, lambda: app.popups and app.popups[-1].winfo_viewable())
        popup = app.popups[-1]
        x, y, width, height = popup._initial_bounds
        assert x == (left + 18 if position.startswith("左") else right - width - 18)
        assert y == (top + 18 if "上" in position else bottom - height - 18)
        check_signal_titlebar(popup, dark=False)
        app.dismiss_popup(popup)


def check_monitor_dropdown(root, combo):
    combo.tk.call("ttk::combobox::Post", combo)
    try:
        pump(root, lambda: popup_ready(combo))
        listbox = f"{combo}.popdown.f.l"
        assert combo.tk.call(listbox, "cget", "-background") == colors.MENU_BG
        assert combo.tk.call(listbox, "cget", "-foreground") == colors.TEXT
        assert combo.tk.call(listbox, "cget", "-selectbackground") == colors.MENU_SELECTED
    finally:
        combo.tk.call("ttk::combobox::Unpost", combo)
        root.update()


def check_signal_titlebar(popup, dark):
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    get_parent = ctypes.windll.user32.GetParent
    get_parent.argtypes = [wintypes.HWND]
    get_parent.restype = wintypes.HWND
    hwnd = get_parent(popup.winfo_id())
    get_attribute = ctypes.windll.dwmapi.DwmGetWindowAttribute
    get_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    value = wintypes.DWORD()
    status = get_attribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    if status != 0:
        status = get_attribute(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
    if sys.getwindowsversion().build >= 22000:
        assert status == 0
    if status == 0:
        assert value.value == dark


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        settings = directory / "settings.json"
        extra_tags = [f"用于窄窗口滚动测试的标签编号{i:02d}，此标签使用较长名称" for i in range(24)]
        atomic_json(settings, dict(DEFAULTS, tags=[*DEFAULTS["tags"], *extra_tags],
                                   sound=False, native=False, speech=False))
        root = create_desktop_window()
        app = App(root, directory, auto_start=False)
        try:
            root.geometry(f"{root.minsize()[0]}x{root.minsize()[1]}")
            pump(root, app.stocks.winfo_ismapped)
            assert [app.tabs.get(index) for index in range(4)] == ["盯盘设置", "信号", "日志", "设置"]
            assert app.tabs.get() == "盯盘设置"
            assert app.skin_var.get() == "浅色" and colors.BG == "#f5f7fa"
            assert app.start_button.winfo_viewable()
            assert not app.tag_editor.winfo_viewable()
            watch_buttons = {widget.cget("text") for widget in descendants(app.watch_tab)
                             if isinstance(widget, (CTkButton, ttk.Button))}
            assert {"开始盯盘", "刷新行情", "导入通达信自选", "设置通达信目录"} <= watch_buttons
            assert {"保存设置", "测试弹窗"}.isdisjoint(watch_buttons)

            check_tab_skin(app)
            check_page_edges(root, app)
            check_hidden_settings_survives_scaling(root, app)
            app.tabs._segmented_button._buttons_dict["设置"].invoke()
            root.update()
            assert app.tabs.get() == "设置"
            check_tab_skin(app)
            check_light_buttons(app)
            check_option_rows(root, app.skin_select, ("浅色", "深色"))["浅色"].invoke()
            groups = {widget.title_label.cget("text") for widget in descendants(app.settings_tab)
                      if isinstance(widget, Card) and widget.title_label is not None}
            assert groups == {"标签设置", "提醒设置"}
            assert app.tag_editor.winfo_viewable() and app.popup_monitor_select.winfo_viewable()
            assert not app.stocks.winfo_ismapped()
            check_settings_scroll(root, app)

            editor = app.tag_editor
            editor.add_button.invoke()
            editor.entry.insert(0, "专项测试")
            editor.entry.event_generate("<FocusOut>")
            assert app.stocks.tag_options[-1] == app.signal_table.options[-1] == "专项测试"
            remove = next(child for child in editor.chips["专项测试"].winfo_children()
                          if isinstance(child, ttk.Button))
            remove.invoke()
            assert "专项测试" not in app.stocks.tag_options and "专项测试" not in app.signal_table.options

            buttons = {widget.cget("text"): widget for widget in descendants(app.settings_tab)
                       if isinstance(widget, (CTkButton, ttk.Button))}
            app.setting_vars["interval"].set("5")
            buttons["保存设置"].invoke()
            assert json.loads(settings.read_text(encoding="utf-8"))["interval"] == 5
            app.settings_canvas.yview_moveto(1)
            root.update()
            check_monitor_dropdown(root, app.popup_monitor_select)
            check_popup_positions(root, app)
            assert app.tabs.get() == "设置"
            app.tabs.set("盯盘设置")
            pump(root, app.stocks.winfo_ismapped)
            assert not app.tag_editor.winfo_viewable()

            app.tabs.set("日志")
            root.update()
            assert not app.history_filters.expanded and app.history.winfo_height() > 60
            app.history_filters.expand()
            root.update()
            assert app.history_filter_canvas.winfo_viewable()
            app.history_filters.collapse()
            app.tabs.set("设置")
            app.settings_canvas.yview_moveto(0)
            root.update()
            stock_table = app.stocks
            check_option_rows(root, app.skin_select, ("浅色", "深色"))["深色"].invoke()
            root.update()
            assert colors.BG == "#0e0f12" and root.cget("fg_color") == colors.BG
            assert app.start_button.cget("fg_color") == colors.PRIMARY
            assert ttk.Style(root).lookup("Page.TFrame", "background") == colors.BG
            assert app.stocks is stock_table
            assert ttk.Style(root).lookup("Treeview", "fieldbackground") == colors.SURFACE
            assert app.tabs.get() == "设置" and app.config["interval"] == 5
            check_tab_skin(app)
            root.geometry(f"{min(root.winfo_width() + 200, root.maxsize()[0])}x{root.winfo_height()}")
            root.update()
            check_page_edges(root, app)
            dark_rows = check_option_rows(root, app.skin_select, ("浅色", "深色"))
            dark_rows["深色"].invoke()
            app.settings_canvas.yview_moveto(1)
            root.update()
            check_monitor_dropdown(root, app.popup_monitor_select)
            app.test_popup()
            pump(root, lambda: app.popups and app.popups[-1].winfo_viewable())
            alert = app.popups[-1]
            check_signal_titlebar(alert, dark=True)
            app.skin_select.set("浅色")
            app.change_skin("浅色")
            check_signal_titlebar(alert, dark=False)
            app.dismiss_popup(alert)
            app.skin_select.set("深色")
            app.change_skin("深色")
        finally:
            app.close()

        root = create_desktop_window()
        restored = App(root, directory, auto_start=False)
        try:
            root.update()
            assert restored.skin_var.get() == "深色" and colors.BG == "#0e0f12"
            restored.tabs.set("设置")
            restored.skin_select.set("浅色")
            restored.change_skin("浅色")
            root.update()
            assert colors.BG == "#f5f7fa" and restored.start_button.cget("fg_color") == colors.PRIMARY
            assert json.loads(settings.read_text(encoding="utf-8"))["ui_skin"] == "light"
        finally:
            restored.close()
    print("SETTINGS TAB SMOKE PASSED")


if __name__ == "__main__":
    smoke()
