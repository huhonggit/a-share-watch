"""离线核对主界面、通知和模态提示；--preview 用于人工视觉检查。"""
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ctk_kit import CTkButton

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from stock_search import Stock
from test_engine import sample
from ui_theme import colors, dialogs


def smoke(preview=False):
    errors = []
    with tempfile.TemporaryDirectory(prefix="AShareWatch-element-") as temporary:
        directory = Path(temporary)
        stocks = [{"code": code, "name": name, "enabled": True} for code, name in
                  (("sh600000", "浦发银行"), ("sz000001", "平安银行"), ("sh600519", "贵州茅台"))]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stocks=stocks,
                    sound=False, native=False, duration=120))
        root = create_desktop_window()
        root.report_callback_exception = lambda *args: errors.append(args)
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            style = ttk.Style(root)
            assert root.cget("fg_color") == style.lookup("Page.TFrame", "background") == colors.BG
            assert style.lookup("Treeview", "fieldbackground") == colors.SURFACE
            assert style.lookup("Accent.TButton", "background") == colors.PRIMARY
            assert style.lookup("Treeview", "background", ("selected",)) == colors.PRIMARY_LIGHT
            assert app.signal_table.itemcget("check-label:dealer", "fill") == colors.TEXT
            assert app.signal_table.itemcget("check-icon:dealer", "image") == str(app.signal_table.check_images["on"])
            for index, stock in enumerate(stocks):
                snapshot = sample([9.8, 10.1, 9.9, 10.4, 10.2], ["0930", "0945", "1000", "1015", "1030"])
                snapshot.code, snapshot.name = stock["code"], stock["name"]
                snapshot.current = 10.2 if index != 1 else 9.8
                snapshot.previous, snapshot.opening = 10, 10.05
                app.snapshots[snapshot.code] = (snapshot, 9.6, 10.8)
                app.render_snapshot(snapshot, 9.6, 10.8)
            root.update()
            assert app.stocks.bbox("sh600000")[3] == 50
            app.stocks.selection_set("sh600000")
            root.update()
            assert app.stocks.code_labels["sh600000"].cget("fg") == colors.TEXT
            assert app.stocks.quote_labels[("sh600000", "price")].cget("fg") == colors.DANGER
            app.stocks.selection_remove("sh600000")
            app.setting_vars["interval"].set("1")
            assert app.read_settings() and app.config["interval"] == 1
            app.log("信号", "sh600000", "浦发银行", "分时买入 · 价格 10.200，支撑 9.600 / 阻力 10.800", "分时买入")
            app.notify([{"code": "sh600000", "name": "浦发银行（模拟）", "signal": "moneybag",
                         "detail": "分时买入信号已触发，当前价格 10.200。此处为离线样式预览。"}])
            root.update()
            popup = app.popups[-1]
            assert popup.cget("bg") == colors.SURFACE
            assert popup.winfo_children()[0].cget("bg") == colors.PRIMARY
            assert popup.winfo_children()[1].cget("fg") == colors.TEXT
            if preview:
                root.title("A 股盯盘 · ctk-kit 风格预览（模拟）")
                root.protocol("WM_DELETE_WINDOW", app.close)
                root.after(300000, app.close)
                root.mainloop()
                return

            picker = app.stock_picker
            picker.results = [Stock("sh600000", "浦发银行", "PFYH")]
            picker.show()
            root.update()
            assert picker.popup.cget("bg") == colors.BORDER
            picker.dismiss()
            app.stocks.selection_set("sh600000")
            app.edit_stock()
            root.update()
            edit = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == "编辑盯盘股票")
            assert edit.cget("bg") == colors.SURFACE and root.grab_current() == edit
            root.after(200, root.quit)
            root.mainloop()
            assert popup.state() == "withdrawn"

            def inspect_dialog():
                window = next(w for w in edit.winfo_children() if isinstance(w, tk.Toplevel))
                try:
                    assert window.cget("bg") == colors.SURFACE
                    assert window.winfo_children()[0].winfo_children()[0].cget("fg") == colors.DANGER
                    assert root.grab_current() == window
                finally:
                    window.destroy()

            root.after(100, inspect_dialog)
            assert dialogs.showerror("提示样式测试", "详细信息可滚动、选择和复制。", parent=edit) == "ok"
            assert root.grab_current() == edit
            edit.destroy()
            root.after(200, root.quit)
            root.mainloop()
            assert popup.winfo_viewable()
            next(w for w in popup.winfo_children() if isinstance(w, CTkButton)).invoke()
            assert not popup.winfo_exists() and popup not in app.popup_timers
            app.test_popup()
            popup = app.popups[-1]
            root.tk.call(popup.protocol("WM_DELETE_WINDOW"))
            assert not popup.winfo_exists() and popup not in app.popup_timers

            def inspect_hidden_parent_dialog():
                window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == "托盘提示测试")
                try:
                    assert window.winfo_viewable(), "主窗口隐藏时提示框仍须可见"
                finally:
                    window.destroy()

            root.withdraw()
            root.after(150, inspect_hidden_parent_dialog)
            assert dialogs.showinfo("托盘提示测试", "主窗口隐藏时也能查看提示。", parent=root) == "ok"
            root.deiconify()
            assert not errors, errors
        finally:
            if not app.closing:
                app.close()
    print("CTK UI SMOKE PASSED: palette, rounded buttons, 50px rows, 1s settings, alert, picker, editor and modal prompts")


if __name__ == "__main__":
    smoke("--preview" in sys.argv)
