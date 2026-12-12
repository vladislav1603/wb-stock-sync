import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main
import wb_client
from config import Settings
from status import SyncStatus


def make_settings(**overrides) -> Settings:
    base = dict(
        wb_token="t",
        content_api_url="https://content",
        marketplace_api_url="https://marketplace",
        common_api_url="https://common",
        warehouse_id="1",
        stocks_csv_path="unused.csv",
        poll_interval_seconds=60,
        max_concurrent_requests=5,
        log_file="unused.log",
        status_host="127.0.0.1",
        status_port=0,
        stock_id_field="sku",
    )
    base.update(overrides)
    return Settings(**base)


def ok_result(barcode, amount):
    return wb_client.UpdateResult(barcode, True, "HTTP 200")


class TestRunOnce(unittest.TestCase):
    @patch("main.wait_for_stable_file", lambda *a, **k: None)
    @patch("wb_client.update_stock")
    @patch("wb_client.fetch_barcode_to_chrtid_map")
    @patch("stocks.read_stocks")
    def test_chrt_map_is_fetched_even_when_file_is_present(self, mock_read, mock_fetch_map, mock_update):
        # Раньше fetch_barcode_to_chrtid_map вызывался ТОЛЬКО когда файла
        # не было. Это была ошибка: в режиме chrtId при обычной работе
        # (файл есть, как почти всегда) соответствие никогда не подтягивалось.
        mock_read.return_value = ({"111": 5}, [])
        mock_fetch_map.return_value = {"111": 999}
        mock_update.side_effect = lambda *a, **k: ok_result(a[3], a[4])

        settings = make_settings(stock_id_field="chrtId")
        main.run_once(settings, SyncStatus(), {})

        mock_fetch_map.assert_called_once()
        mock_update.assert_called_once()
        self.assertEqual(mock_update.call_args.args[-1], 999)  # передан chrtId, не None

    @patch("main.wait_for_stable_file", lambda *a, **k: None)
    @patch("wb_client.update_stock")
    @patch("wb_client.fetch_barcode_to_chrtid_map")
    @patch("stocks.read_stocks")
    def test_missing_file_zeroes_all_known_products(self, mock_read, mock_fetch_map, mock_update):
        mock_read.return_value = (None, [])
        mock_fetch_map.return_value = {"111": 1, "222": 2, "333": 3}
        mock_update.side_effect = lambda *a, **k: ok_result(a[3], a[4])

        settings = make_settings()
        main.run_once(settings, SyncStatus(), {})

        sent_amounts = {c.args[3]: c.args[4] for c in mock_update.call_args_list}
        self.assertEqual(sent_amounts, {"111": 0, "222": 0, "333": 0})

    @patch("main.wait_for_stable_file", lambda *a, **k: None)
    @patch("wb_client.update_stock")
    @patch("stocks.read_stocks")
    def test_unchanged_value_is_not_resent_next_cycle(self, mock_read, mock_update):
        mock_read.return_value = ({"111": 5}, [])
        mock_update.side_effect = lambda *a, **k: ok_result(a[3], a[4])

        settings = make_settings()
        status = SyncStatus()
        cache: dict = {}

        main.run_once(settings, status, cache)
        self.assertEqual(mock_update.call_count, 1)

        main.run_once(settings, status, cache)  # тот же cache, то же значение
        self.assertEqual(mock_update.call_count, 1)  # не выросло — повторно не слали

    @patch("main.wait_for_stable_file", lambda *a, **k: None)
    @patch("wb_client.update_stock")
    @patch("stocks.read_stocks")
    def test_failed_update_is_retried_next_cycle(self, mock_read, mock_update):
        mock_read.return_value = ({"111": 5}, [])
        mock_update.side_effect = [
            wb_client.UpdateResult("111", False, "HTTP 500"),
            wb_client.UpdateResult("111", True, "HTTP 200"),
        ]

        settings = make_settings()
        status = SyncStatus()
        cache: dict = {}

        main.run_once(settings, status, cache)
        main.run_once(settings, status, cache)
        self.assertEqual(mock_update.call_count, 2)  # неуспех не кэшируется как "уже отправлено"


class TestWaitForStableFile(unittest.TestCase):
    def test_missing_file_returns_immediately(self):
        main.wait_for_stable_file("tests_does_not_exist.csv", checks=3, interval=0.05)  # не должно виснуть

    def test_stable_file_returns_quickly(self):
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            f.write(b"a;b\n1;2\n")
            path = f.name
        try:
            main.wait_for_stable_file(path, checks=2, interval=0.05)  # не должно виснуть
        finally:
            os.remove(path)


class TestUpdateStockNeverRaises(unittest.TestCase):
    def test_chrt_id_mode_without_mapping_returns_failure_not_exception(self):
        # build_stock_payload бросает ValueError, если chrt_id=None в режиме
        # chrtId. update_stock обязан это перехватить сам.
        result = wb_client.update_stock(
            "https://marketplace", "t", "1", "111", 5, stock_id_field="chrtId", chrt_id=None
        )
        self.assertFalse(result.ok)
        self.assertIn("ошибка", result.detail)


if __name__ == "__main__":
    unittest.main()
