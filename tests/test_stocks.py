import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stocks import read_stocks


def write_csv(tmpdir: str, name: str, text: str) -> str:
    path = os.path.join(tmpdir, name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


class TestReadStocks(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def test_missing_file_returns_none(self):
        path = os.path.join(self.tmpdir, "does_not_exist.csv")
        stocks, warnings = read_stocks(path)
        self.assertIsNone(stocks)
        self.assertEqual(warnings, [])

    def test_empty_file_returns_none(self):
        path = write_csv(self.tmpdir, "empty.csv", "")
        stocks, warnings = read_stocks(path)
        self.assertIsNone(stocks)

    def test_header_only_returns_none(self):
        path = write_csv(self.tmpdir, "header_only.csv", "баркод;остаток\r\n")
        stocks, warnings = read_stocks(path)
        self.assertIsNone(stocks)

    def test_normal_rows(self):
        path = write_csv(
            self.tmpdir,
            "normal.csv",
            "баркод;остаток\r\n2000000000001;10\r\n2000000000002;0\r\n",
        )
        stocks, warnings = read_stocks(path)
        self.assertEqual(stocks, {"2000000000001": 10, "2000000000002": 0})
        self.assertEqual(warnings, [])

    def test_negative_amount_clamped_to_zero(self):
        path = write_csv(
            self.tmpdir, "neg.csv", "баркод;остаток\r\n2000000000001;-3\r\n"
        )
        stocks, warnings = read_stocks(path)
        self.assertEqual(stocks["2000000000001"], 0)
        self.assertEqual(len(warnings), 1)

    def test_unparseable_amount_skips_row(self):
        path = write_csv(
            self.tmpdir,
            "bad.csv",
            "баркод;остаток\r\n2000000000001;н/д\r\n2000000000002;12,5\r\n"
            "2000000000003;\r\n2000000000004;5\r\n",
        )
        stocks, warnings = read_stocks(path)
        self.assertEqual(stocks, {"2000000000004": 5})
        self.assertEqual(len(warnings), 3)

    def test_duplicate_barcode_last_wins(self):
        path = write_csv(
            self.tmpdir,
            "dup.csv",
            "баркод;остаток\r\n2000000000001;57\r\n2000000000001;97\r\n",
        )
        stocks, warnings = read_stocks(path)
        self.assertEqual(stocks["2000000000001"], 97)

    def test_real_sample_file(self):
        sample = os.path.join(os.path.dirname(__file__), "..", "stocks.example.csv")
        stocks, warnings = read_stocks(sample)
        self.assertIsNotNone(stocks)
        self.assertEqual(len(stocks), 3032)
        self.assertEqual(len(warnings), 5)


if __name__ == "__main__":
    unittest.main()
