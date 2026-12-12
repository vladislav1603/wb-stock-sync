"""
WB_WAREHOUSE_ID нигде не выдаётся заранее — его нужно один раз узнать через
API. Запусти: python discover_warehouse.py (нужны уже заполненные
WB_TOKEN и WB_MARKETPLACE_API_URL в .env). Полученный id впиши в .env.
"""

from __future__ import annotations

import json
import os

from dotenv import load_dotenv

import wb_client

if __name__ == "__main__":
    load_dotenv()
    token = os.environ["WB_TOKEN"]
    marketplace_url = os.environ["WB_MARKETPLACE_API_URL"].rstrip("/")

    warehouses = wb_client.list_warehouses(marketplace_url, token)
    print(json.dumps(warehouses, ensure_ascii=False, indent=2))
    print()
    print("Возьми нужный id отсюда и пропиши его в .env как WB_WAREHOUSE_ID.")
