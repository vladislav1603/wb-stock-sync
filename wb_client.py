"""
Общение с Wildberries Seller API.

ВАЖНО — то, что НЕ проверено на реальной песочнице (сети туда отсюда нет),
а взято по документации/открытым источникам, и стоит перепроверить в первую
сессию:
  1. Заголовок авторизации — здесь "Authorization: <токен>" без "Bearer ".
  2. Метод обновления остатка — PUT {marketplace_api_url}/api/v3/stocks/{warehouseId}
     с телом {"stocks": [{"sku": "<баркод>", "amount": <число>}]}.
  3. Есть признаки, что WB в течение 2026 года переводит эти методы с баркода
     (sku) на числовой chrtId — см. README. Если песочница вернёт 400 на sku,
     переключи Settings.stock_id_field на "chrtId" — для этого в коде уже
     есть fetch_barcode_to_chrtid_map().
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Iterable

import requests

log = logging.getLogger("wb_sync")

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_BACKOFF_SECONDS = 30
MAX_ATTEMPTS_PER_CYCLE = 5  # дальше не долбим — следующий проход (через минуту)
# сам попробует этот же товар снова, когда перечитает CSV.

# Настоящая песочница на параллельные запросы отвечала 429 (см. разбор в
# чате) — одного backoff на отдельный запрос недостаточно, если другие
# потоки продолжают слать запросы в это же время. Поэтому вдобавок к
# повторам на уровне одного запроса нужен ОБЩИЙ, на все потоки сразу,
# ограничитель: не чаще чем раз в REQUEST_INTERVAL_SECONDS, и общая пауза
# ("остыть всем") на некоторое время после 429 от любого из них.
try:
    REQUEST_INTERVAL_SECONDS = max(0.0, float(os.environ.get("WB_REQUEST_INTERVAL_SECONDS", "0.5")))
except ValueError:
    REQUEST_INTERVAL_SECONDS = 0.5


class _GlobalRateLimiter:
    def __init__(self, interval_seconds: float):
        self.interval_seconds = interval_seconds
        self.lock = threading.Lock()
        self.next_request_time = 0.0
        self.cooldown_until = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            allowed_at = max(self.next_request_time, self.cooldown_until)
            delay = allowed_at - now
            self.next_request_time = max(allowed_at, now) + self.interval_seconds
        if delay > 0:
            time.sleep(delay)

    def impose_cooldown(self, seconds: float) -> None:
        if seconds <= 0:
            return
        with self.lock:
            self.cooldown_until = max(self.cooldown_until, time.monotonic() + seconds)


_rate_limiter = _GlobalRateLimiter(REQUEST_INTERVAL_SECONDS)


def _mask(headers: dict) -> dict:
    masked = dict(headers)
    if "Authorization" in masked:
        masked["Authorization"] = "***masked***"
    return masked


def _log_exchange(method: str, url: str, headers: dict, body, response: requests.Response | None, error: Exception | None) -> None:
    if error is not None:
        log.info("-> %s %s headers=%s body=%s", method, url, _mask(headers), body)
        log.info("<- ОШИБКА СЕТИ: %s", error)
        return
    log.info("-> %s %s headers=%s body=%s", method, url, _mask(headers), body)
    log.info("<- %s %s", response.status_code, response.text)


def request_with_retry(
    method: str,
    url: str,
    headers: dict,
    json_body: dict | None = None,
    timeout: float = 15.0,
) -> requests.Response | None:
    """
    Шлёт запрос, логирует запрос и ответ целиком, повторяет с увеличивающейся
    паузой при сетевых ошибках, 429 и 5xx. На прочих кодах (400/401/403/404
    и т.п.) — это постоянная ошибка, возвращает ответ как есть без повтора.
    Если закончились попытки в этом цикле — возвращает None (вызывающий код
    считает это неудачей на этот проход).
    """
    for attempt in range(1, MAX_ATTEMPTS_PER_CYCLE + 1):
        _rate_limiter.wait()  # общий интервал между ЛЮБЫМИ запросами, из любого потока

        try:
            response = requests.request(method, url, headers=headers, json=json_body, timeout=timeout)
        except requests.RequestException as exc:
            _log_exchange(method, url, headers, json_body, None, exc)
            if attempt == MAX_ATTEMPTS_PER_CYCLE:
                return None
            time.sleep(min(2**attempt, MAX_BACKOFF_SECONDS))
            continue

        _log_exchange(method, url, headers, json_body, response, None)

        if response.status_code not in RETRYABLE_STATUS_CODES:
            return response  # финальный ответ — успех ИЛИ постоянная ошибка

        if attempt == MAX_ATTEMPTS_PER_CYCLE:
            return response  # отдаём последний ответ, пусть вызывающий код решит

        delay = min(2**attempt, MAX_BACKOFF_SECONDS)
        retry_after = response.headers.get("Retry-After") or response.headers.get("X-Ratelimit-Retry")
        if retry_after and retry_after.isdigit():
            delay = max(delay, int(retry_after))
        if response.status_code == 429:
            # 429 — сигнал, что лимит выбрала песочница В ЦЕЛОМ, а не только
            # этот один запрос. Объявляем общую паузу всем потокам; саму
            # паузу выдержит _rate_limiter.wait() в начале следующего
            # витка — отдельный time.sleep() здесь не нужен (иначе ждали бы
            # дважды подряд одно и то же).
            _rate_limiter.impose_cooldown(delay)
        else:
            time.sleep(delay)

    return None  # сюда не дойдём, но для mypy/читаемости


@dataclass
class UpdateResult:
    barcode: str
    ok: bool
    detail: str


def build_stock_payload(barcode: str, amount: int, stock_id_field: str, chrt_id: int | None) -> dict:
    if stock_id_field == "chrtId":
        if chrt_id is None:
            raise ValueError(f"нет chrtId для баркода {barcode}, а STOCK_ID_FIELD=chrtId")
        return {"stocks": [{"chrtId": chrt_id, "amount": amount}]}
    return {"stocks": [{"sku": barcode, "amount": amount}]}


def update_stock(
    marketplace_api_url: str,
    token: str,
    warehouse_id: str,
    barcode: str,
    amount: int,
    stock_id_field: str = "sku",
    chrt_id: int | None = None,
) -> UpdateResult:
    """Обновляет остаток ОДНОГО товара отдельным запросом (так требует ТЗ —
    чтобы сразу было видно, на каком товаре случилась ошибка).

    Никогда не бросает исключение наружу: эта функция выполняется в пуле
    потоков (см. main.py), и необработанное исключение в одной задаче
    испортило бы сбор результатов по ВСЕМ остальным товарам пула. Любая
    непредвиденная ошибка — это тоже просто "не прошло" для этого товара."""
    try:
        url = f"{marketplace_api_url}/api/v3/stocks/{warehouse_id}"
        headers = {"Authorization": token, "Content-Type": "application/json"}
        body = build_stock_payload(barcode, amount, stock_id_field, chrt_id)

        response = request_with_retry("PUT", url, headers, body)

        if response is None:
            return UpdateResult(barcode, False, "не отвечает после всех попыток в этом цикле")
        if response.ok:
            return UpdateResult(barcode, True, f"HTTP {response.status_code}")
        return UpdateResult(barcode, False, f"HTTP {response.status_code}: {response.text[:300]}")
    except Exception as exc:
        log.exception("Непредвиденная ошибка при обновлении %s", barcode)
        return UpdateResult(barcode, False, f"внутренняя ошибка: {exc}")


def list_warehouses(marketplace_api_url: str, token: str) -> list[dict]:
    """GET /api/v3/warehouses — чтобы один раз узнать свой warehouseId
    (см. discover_warehouse.py)."""
    url = f"{marketplace_api_url}/api/v3/warehouses"
    headers = {"Authorization": token}
    response = request_with_retry("GET", url, headers)
    if response is None or not response.ok:
        raise RuntimeError(f"не удалось получить список складов: {response}")
    return response.json()


def fetch_barcode_to_chrtid_map(content_api_url: str, token: str, page_limit: int = 100) -> dict[str, int]:
    """
    POST {content_api_url}/content/v2/get/cards/list — список карточек
    товара постранично (у WB лимит ~100 карточек за раз). Из каждой карточки
    берём баркоды (skus) и chrtID по размерам.

    Используется в двух местах:
      - если окажется, что для остатков нужен chrtId, а не баркод;
      - чтобы получить полный список "всех наших товаров" для обнуления,
        когда stocks.csv отсутствует или пуст (см. main.py).

    НЕ проверено на вашей песочнице — поля ответа могут немного отличаться,
    сверь с реальным ответом и поправь при необходимости.
    """
    url = f"{content_api_url}/content/v2/get/cards/list"
    headers = {"Authorization": token, "Content-Type": "application/json"}

    mapping: dict[str, int] = {}
    cursor: dict = {"limit": page_limit}
    max_pages = 200  # 200 * 100 = 20000 карточек с запасом; защита от
    # зацикливания, если форма ответа песочницы отличается от ожидаемой

    for _ in range(max_pages):
        body = {"settings": {"cursor": cursor, "filter": {"withPhoto": -1}}}
        response = request_with_retry("POST", url, headers, body)
        if response is None or not response.ok:
            raise RuntimeError(f"не удалось получить список карточек: {response}")

        data = response.json()
        cards = data.get("cards", [])
        for card in cards:
            for size in card.get("sizes", []):
                chrt_id = size.get("chrtID")
                for barcode in size.get("skus", []):
                    if chrt_id is not None:
                        mapping[barcode] = chrt_id

        next_cursor = data.get("cursor", {})
        total = next_cursor.get("total", 0)
        if total < page_limit:
            break  # последняя страница
        cursor = {
            "limit": page_limit,
            "updatedAt": next_cursor.get("updatedAt"),
            "nmID": next_cursor.get("nmID"),
        }
    else:
        log.warning(
            "Пагинация карточек остановлена по защитному пределу (%d страниц), "
            "а не потому что карточки закончились — проверь форму ответа API",
            max_pages,
        )

    return mapping
