"""检查 Element 复选框的点击、键盘、半选、禁用和变量回调清理。"""
import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui_theme import colors, ElementCheckbutton, apply_theme


def smoke():
    root = tk.Tk()
    apply_theme(root, 50)
    errors, calls = [], []
    root.report_callback_exception = lambda *args: errors.append(args)
    value = tk.IntVar(value=0)
    check = ElementCheckbutton(root, text="复选框键盘与点击测试", variable=value,
                               command=lambda: calls.append(value.get()))
    check.pack(padx=20, pady=20)
    try:
        root.update()
        assert check.cget("fg") == colors.REGULAR
        check.event_generate("<Enter>")
        root.update()
        hover = str(check.cget("image"))
        check.event_generate("<Leave>")
        root.update()
        assert str(check.cget("image")) != hover

        # 点击标签区域也能勾选，只执行一次回调。
        x, y = check.winfo_width() - 15, check.winfo_height() // 2
        check.event_generate("<Enter>", x=x, y=y)
        check.event_generate("<ButtonPress-1>", x=x, y=y)
        check.event_generate("<ButtonRelease-1>", x=x, y=y)
        root.update()
        assert value.get() == 1 and calls == [1] and check.cget("fg") == colors.TEXT, (value.get(), calls, check.cget("fg"), check.cget("state"))

        check.focus_force()
        root.update()
        check.event_generate("<KeyPress-space>")
        check.event_generate("<KeyRelease-space>")
        root.update()
        assert value.get() == 0 and calls == [1, 0]

        value.set(-1)
        root.update()
        assert check.cget("fg") == colors.TEXT
        assert str(check.cget("tristateimage")) != str(check.cget("selectimage"))
        check.invoke()
        assert value.get() == 1 and calls == [1, 0, 1], "半选后点击应变为全选"

        check.configure(state="disabled")
        root.update()
        assert check.cget("fg") == colors.DISABLED
        check.invoke()
        check.event_generate("<KeyPress-space>")
        check.event_generate("<KeyRelease-space>")
        root.update()
        assert value.get() == 1 and calls == [1, 0, 1]
        check.configure(state="normal")
        assert check.cget("fg") == colors.TEXT

        assert value.trace_info()
        check.destroy()
        assert not value.trace_info(), "销毁复选框应解除变量回调"
        value.set(0)
        root.update()
        assert not errors, errors
    finally:
        root.destroy()
    print("ELEMENT CHECKBOX SMOKE PASSED: hover, label click, Space, mixed-to-selected, disabled state and trace cleanup")


if __name__ == "__main__":
    smoke()
