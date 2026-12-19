"""不访问外部行情的桌面回归：维护、保存重启、提醒卡片及原生通知。"""
import json
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        formula_paths = (Path(__file__).with_name("fixture_formula.txt"), Path(__file__).with_name("fixture_galaxy.txt"))
        # 模拟旧设置，验证升级保留原股票与勾选状态并补上新增的钱袋子选项。
        config = dict(DEFAULTS, sound=False, signals=["accumulate"], stocks=[{
            "code": "sz000628", "name": "已有股票", "enabled": True}])
        config.pop("settings_version")
        config["formula"] = "old-path-not-used.txt"
        config["history_height"] = 250
        config["history_hidden_types"] = ["运行", "钱袋子（银河分时）", "主力进场（日线）", "庄"]
        atomic_json(path / "settings.json", config)
        root = tk.Tk()
        app = App(root, path, formula_paths, auto_start=False)
        root.update()
        assert app.formula is not None
        assert "moneybag" in app.config["signals"]
        assert app.daily_formula is not None
        assert app.signal_table.rows["moneybag"].name == "钱袋子"
        assert "分时买入" in app.history_filter_checks and "钱袋子（银河分时）" not in app.history_filter_checks
        assert not app.history_filter_vars["分时买入"].get(), "旧名称下取消勾选的记录类型应继续隐藏"
        assert app.signal_table.rows["dealer"].name == "●庄"
        assert "庄" not in app.history_filter_vars and not app.history_filter_vars["分时低吸"].get()
        assert not app.history_filter_vars["强势突破（日线）"].get()
        assert "golden_bull" in app.config["signals"] and "golden_funds_entry" in app.config["signals"]
        assert app.signal_table.rows["batch_sell"].name == "分批出货"
        assert "daily_escape" not in app.signal_table.rows
        assert "dealer" not in app.config["signals"]
        assert app.config["stocks"][0]["code"] == "sz000628"
        assert "history_height" not in app.config
        assert len(app.tabs.tabs()) == 3 and app.tabs.select() == str(app.watch_tab)
        assert app.stocks.winfo_ismapped() and not app.history.winfo_ismapped()
        # 默认由六行翻倍为十二行，拖动实际事件改变高度并保存。
        assert int(app.stocks.cget("height")) == 12
        old_height = app.stocks.winfo_height()
        app.stock_resize.event_generate("<ButtonPress-1>", x=10, y=5, rooty=400)
        row_height = int(ttk.Style(root).lookup(app.stocks.cget("style"), "rowheight"))
        app.stock_resize.event_generate("<B1-Motion>", x=10, y=5, rooty=400 + 3 * row_height)
        app.stock_resize.event_generate("<ButtonRelease-1>", x=10, y=5, rooty=400 + 3 * row_height)
        root.update()
        stock_height = app.stocks.winfo_height()
        assert stock_height == old_height + 3 * row_height
        assert app.config["stock_rows"] == 15
        app.log("测试", "sz000628", "", "隐藏记录页时也应更新")
        pump(root, lambda: not app.pending_history)
        records = app.history.get_children()
        app.tabs.select(app.records_tab)
        root.update()
        assert app.history.winfo_ismapped() and not app.stocks.winfo_ismapped()
        assert app.history.get_children() == records
        app.tabs.select(app.watch_tab)
        root.update()
        assert not hasattr(app, "path_var"), "不应显示公式选择"
        assert app.notifier.icon_handle, "应用通知图标加载失败"
        app.setting_vars["interval"].set("1")
        assert app.read_settings() and app.config["interval"] == 1
        app.tabs.select(app.signals_tab)
        root.update()
        table = app.signal_table
        assert table.winfo_ismapped()
        assert table.winfo_children() == [table.tag_select] and not table.tag_select.winfo_ismapped()
        assert all((key, "toggle") in table.actions for key in app.signal_vars)

        def click_signal_action(key, action):
            left, top, right, bottom = table.actions[key, action]
            total = int(table.cget("scrollregion").split()[-1])
            table.yview_moveto(top / total)
            root.update()
            x = int((left + right) / 2)
            y = int((top + bottom) / 2 - table.canvasy(0))
            table.event_generate("<ButtonPress-1>", x=x, y=y)
            table.event_generate("<ButtonRelease-1>", x=x, y=y)
            root.update()

        def choose_tag(index):
            click_signal_action("moneybag", "tag")
            assert table.tag_select.winfo_ismapped()
            listbox = f"{table.tag_popdown}.f.l"
            assert root.tk.call(listbox, "get", 1) == "抓板"
            root.tk.call(listbox, "selection", "clear", 0, "end")
            root.tk.call(listbox, "selection", "set", index)
            root.tk.call("ttk::combobox::LBSelected", listbox)
            root.update()
            assert not table.tag_select.winfo_ismapped()

        choose_tag(1)
        assert app.signal_tag_vars["moneybag"].get() == app.config["signal_tags"]["moneybag"] == "抓板"
        choose_tag(0)
        assert app.signal_tag_vars["moneybag"].get() == "普通"
        click_signal_action("moneybag", "toggle")
        click_signal_action("golden_bull", "toggle")
        app.sound_check.invoke()
        app.native_check.invoke()
        saved = json.loads((path / "settings.json").read_text(encoding="utf-8"))
        assert "moneybag" not in saved["signals"]
        assert "golden_bull" not in saved["signals"] and "golden_funds_entry" in saved["signals"]
        assert saved["sound"] and not saved["native"]
        app.sound_check.invoke()
        app.native_check.invoke()
        app.code_var.set("600000")
        app.name_var.set("回归测试")
        app.add_stock()
        assert app.stocks.exists("sh600000")
        app.stocks.selection_set("sh600000")
        app.toggle_stock()
        assert not app.config["stocks"][1]["enabled"]
        app.toggle_stock()
        app.signal_vars["dealer"].set(False)
        app.setting_vars["tolerance"].set("0.5")
        assert app.read_settings()
        assert "dealer" not in app.config["signals"]
        app.notify([{"code": "sh600000", "name": "自动回归（模拟）", "signal": "moneybag", "detail": "测试钱袋子弹窗与原生通知。"}])
        root.update()
        assert len(app.popups) == 1
        assert app.popups[0].attributes("-topmost")
        if sys.platform == "win32":
            assert app.notifier.added, "原生通知创建失败"
        app.tabs.select(app.records_tab)
        root.update()
        app.close()
        root = tk.Tk()
        restored = App(root, path, formula_paths, auto_start=False)
        root.update()
        assert restored.config["tolerance"] == 0.5
        assert restored.config["interval"] == 1
        assert restored.tabs.select() == str(restored.watch_tab)
        assert restored.config["stock_rows"] == 15
        assert restored.stocks.winfo_height() == stock_height
        assert restored.config["stocks"][0]["code"] == "sz000628"
        assert restored.config["stocks"][1]["code"] == "sh600000"
        assert "dealer" not in restored.config["signals"]
        assert "moneybag" not in restored.config["signals"]
        assert "golden_bull" not in restored.config["signals"] and "golden_funds_entry" in restored.config["signals"]
        assert not restored.sound_var.get() and restored.native_var.get()
        assert not restored.history_filter_vars["强势突破（日线）"].get()
        restored.stocks.selection_set("sh600000")
        restored.remove_stock()
        assert len(restored.config["stocks"]) == 1
        restored.close()
        print("UI SMOKE PASSED: upgrade, hidden formula controls, visible checkboxes, immediate persistence, moneybag popup, native notification")


if __name__ == "__main__":
    smoke()
