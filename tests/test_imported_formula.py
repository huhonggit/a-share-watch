import unittest
from imported_formula import ImportedFormula, compile_imports


class ImportedFormulaTests(unittest.TestCase):
    def test_recognizes_conditions_and_keeps_stable_keys_after_deletion(self):
        entry = {"name": "demo.txt", "period": "daily", "text":
                 "D:=C>REF(C,1);DRAWTEXT(D,L,'上涨');DRAWICON(D,L,9);买入:CROSS(C,MA(C,3));"
                 "基准:90;DRAWTEXT(UNKNOWN(C),H,'不支持');"}
        formula = ImportedFormula(**entry)
        self.assertEqual(list(formula.labels.values()), ["上涨", "买入"])
        self.assertIn("不支持", formula.errors)
        first, second = formula.labels
        self.assertEqual(list(compile_imports([{**entry, "removed": [first]}])[0].labels), [second])
