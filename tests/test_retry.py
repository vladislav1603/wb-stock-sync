import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import wb_client


def fake_response(status_code, text="{}", headers=None):
    r = MagicMock()
    r.status_code = status_code
    r.ok = 200 <= status_code < 300
    r.text = text
    r.headers = headers or {}
    r.json.return_value = {}
    return r


class TestRequestWithRetry(unittest.TestCase):
    """Эти тесты — про решения request_with_retry (повторять/не повторять),
    а не про общий ограничитель частоты запросов, поэтому сам лимитер
    здесь приглушён до пустышки (interval=0, без общего "остывания")."""

    def setUp(self):
        patcher = patch("wb_client._rate_limiter", wb_client._GlobalRateLimiter(0.0))
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_success_first_try_no_retry(self, mock_request, mock_sleep):
        mock_request.return_value = fake_response(200)
        result = wb_client.request_with_retry("PUT", "http://x", {})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(mock_request.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_permanent_error_not_retried(self, mock_request, mock_sleep):
        mock_request.return_value = fake_response(400, text="bad request")
        result = wb_client.request_with_retry("PUT", "http://x", {})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(mock_request.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_retryable_error_then_success(self, mock_request, mock_sleep):
        mock_request.side_effect = [fake_response(500), fake_response(500), fake_response(200)]
        result = wb_client.request_with_retry("PUT", "http://x", {})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(mock_request.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_gives_up_after_max_attempts(self, mock_request, mock_sleep):
        mock_request.return_value = fake_response(503)
        result = wb_client.request_with_retry("PUT", "http://x", {})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(mock_request.call_count, wb_client.MAX_ATTEMPTS_PER_CYCLE)

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_network_exception_is_retried(self, mock_request, mock_sleep):
        import requests as real_requests
        mock_request.side_effect = [
            real_requests.ConnectionError("boom"),
            fake_response(200),
        ]
        result = wb_client.request_with_retry("PUT", "http://x", {})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)

    @patch("wb_client.time.sleep", return_value=None)
    @patch("wb_client.requests.request")
    def test_retry_after_header_is_respected(self, mock_request, mock_sleep):
        mock_request.side_effect = [
            fake_response(429, headers={"Retry-After": "7"}),
            fake_response(200),
        ]
        wb_client.request_with_retry("PUT", "http://x", {})
        mock_sleep.assert_called_once()
        self.assertAlmostEqual(mock_sleep.call_args.args[0], 7, delta=0.5)


class TestBuildStockPayload(unittest.TestCase):
    def test_sku_mode(self):
        payload = wb_client.build_stock_payload("123", 5, "sku", None)
        self.assertEqual(payload, {"stocks": [{"sku": "123", "amount": 5}]})

    def test_chrt_id_mode(self):
        payload = wb_client.build_stock_payload("123", 5, "chrtId", 999)
        self.assertEqual(payload, {"stocks": [{"chrtId": 999, "amount": 5}]})

    def test_chrt_id_mode_without_mapping_raises(self):
        with self.assertRaises(ValueError):
            wb_client.build_stock_payload("123", 5, "chrtId", None)


class TestGlobalRateLimiter(unittest.TestCase):
    @patch("wb_client.time.sleep", return_value=None)
    def test_spaces_out_consecutive_calls(self, mock_sleep):
        limiter = wb_client._GlobalRateLimiter(0.5)
        limiter.wait()
        limiter.wait()
        limiter.wait()
        # Первый вызов не ждёт (слот свободен), второй и третий — ждут,
        # потому что "последующий" слот уже занят предыдущим вызовом.
        self.assertEqual(mock_sleep.call_count, 2)

    @patch("wb_client.time.sleep", return_value=None)
    def test_cooldown_delays_next_wait(self, mock_sleep):
        limiter = wb_client._GlobalRateLimiter(0.0)
        limiter.impose_cooldown(5)
        limiter.wait()
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertGreater(mock_sleep.call_args.args[0], 0)

    def test_cooldown_never_shortens_existing_cooldown(self):
        limiter = wb_client._GlobalRateLimiter(0.0)
        limiter.impose_cooldown(10)
        before = limiter.cooldown_until
        limiter.impose_cooldown(1)  # короче прежнего — не должен откатить назад
        self.assertEqual(limiter.cooldown_until, before)


if __name__ == "__main__":
    unittest.main()
