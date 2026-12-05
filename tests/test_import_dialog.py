import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import App


class ImportDialogTests(unittest.TestCase):
    def test_wrong_suffix_is_reported_before_reading(self):
        with patch("app.filedialog.askopenfilename", return_value="sample.csv") as select, \
             patch("app.read_text") as read, patch("app.messagebox.showerror") as error:
            App.import_signal_file(SimpleNamespace(root=None), "daily")
        self.assertEqual(select.call_args.kwargs["filetypes"], [("TXT 公式", "*.txt")])
        read.assert_not_called()
        self.assertIn(".txt", error.call_args.args[1])

    def test_buttons_pass_period_and_accept_uppercase_txt(self):
        for period in ("daily", "minute"):
            with self.subTest(period=period), patch("app.filedialog.askopenfilename", return_value="sample.TXT"), \
                 patch("app.read_text", return_value="DRAWTEXT(C>0,C,'测试');"), patch("app.messagebox.showinfo"):
                app = SimpleNamespace(root=None, imports=(), config={"imported_formulas": [], "signals": []},
                                      update_imported_signals=lambda *_: True)
                with patch.object(app, "update_imported_signals", wraps=app.update_imported_signals) as update:
                    App.import_signal_file(app, period)
                    self.assertEqual(update.call_args.args[0][0]["period"], period)
