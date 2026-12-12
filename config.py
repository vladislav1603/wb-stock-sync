"""
Настройки сервиса. Всё приходит из переменных окружения — ни адреса API,
ни токен нигде не зашиты в код. Для локальной разработки их удобно класть
в файл .env (см. .env.example) — python-dotenv подхватит его сам.

Так и было требование в ТЗ: "Адреса API и токен должны задаваться настройкой".
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # подхватывает .env из текущей папки, если он есть


class ConfigError(RuntimeError):
    """Не хватает обязательной настройки."""


def _get_required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(
            f"Не задана переменная окружения {name}. "
            f"Скопируй .env.example в .env и заполни значения."
        )
    return value


def _get_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    wb_token: str
    content_api_url: str
    marketplace_api_url: str
    common_api_url: str
    warehouse_id: str
    stocks_csv_path: str
    poll_interval_seconds: int
    max_concurrent_requests: int
    log_file: str
    status_host: str
    status_port: int
    # "sku" — слать баркод как есть (как написано в ТЗ исходно).
    # "chrtId" — слать числовой ID размера; понадобится, если песочница
    # не примет голый баркод (см. README, пункт про баркод/chrtId).
    stock_id_field: str


def load_settings() -> Settings:
    stock_id_field = os.environ.get("STOCK_ID_FIELD", "sku")
    if stock_id_field not in ("sku", "chrtId"):
        raise ConfigError("STOCK_ID_FIELD должен быть 'sku' или 'chrtId'")

    return Settings(
        wb_token=_get_required("WB_TOKEN"),
        content_api_url=_get_required("WB_CONTENT_API_URL").rstrip("/"),
        marketplace_api_url=_get_required("WB_MARKETPLACE_API_URL").rstrip("/"),
        common_api_url=_get_required("WB_COMMON_API_URL").rstrip("/"),
        warehouse_id=_get_required("WB_WAREHOUSE_ID"),
        stocks_csv_path=os.environ.get("STOCKS_CSV_PATH", "./stocks.csv"),
        poll_interval_seconds=_get_int("POLL_INTERVAL_SECONDS", 60),
        max_concurrent_requests=_get_int("MAX_CONCURRENT_REQUESTS", 10),
        log_file=os.environ.get("LOG_FILE", "./wb_sync.log"),
        status_host=os.environ.get("STATUS_HOST", "0.0.0.0"),
        status_port=_get_int("STATUS_PORT", 8000),
        stock_id_field=stock_id_field,
    )
