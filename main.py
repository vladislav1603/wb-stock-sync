"""
Точка входа. Запуск: python main.py
Один проход и выход (для шага "Проверка" из условия задания): python main.py --once
Ничего не ждёт и не останавливается для подтверждения при первом запуске.

Раз в POLL_INTERVAL_SECONDS секунд:
  1. читает stocks.csv (предварительно убедившись, что файл не пишется
     прямо сейчас складской программой);
  2. если файла нет / он пустой -> обнуляет остатки по всем известным товарам;
  3. иначе отправляет на WB то, что прочитал (каждый товар — отдельным
     запросом, по несколько запросов одновременно), пропуская товары, чьё
     значение не изменилось с последней успешной отправки;
  4. обновляет страницу статуса на http://host:port/.
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import config
import stocks as stocks_module
import wb_client
from status import SyncStatus, make_app

log = logging.getLogger("wb_sync")


def setup_logging(log_file: str) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def wait_for_stable_file(path: str, checks: int = 3, interval: float = 0.2) -> None:
    """Складская программа может как раз в момент опроса дописывать файл.
    Ждём, пока размер файла не перестанет меняться, прежде чем читать —
    иначе можно словить обрезанную выгрузку. Если файла нет — выходим сразу,
    это не наша забота здесь (разберётся read_stocks)."""
    previous_size = None
    stable_checks = 0
    for _ in range(checks * 5):  # с запасом, но не бесконечно
        if not os.path.exists(path):
            return
        size = os.path.getsize(path)
        if size == previous_size:
            stable_checks += 1
            if stable_checks >= checks:
                return
        else:
            stable_checks = 0
        previous_size = size
        time.sleep(interval)


def ensure_chrt_map_cached(settings: config.Settings, cache: dict) -> dict[str, int]:
    """Кэширует {баркод: chrtId} при первом обращении. Нужен в двух местах:
    для режима STOCK_ID_FIELD=chrtId и для списка "всех товаров" при
    обнулении — поэтому вызывается из обоих, а не только из одного места
    (в прошлой версии он наполнялся ТОЛЬКО когда файла не было, и режим
    chrtId при обычной работе с файлом просто не работал — это была
    ошибка, исправлено)."""
    if "barcode_to_chrt_id" not in cache:
        log.info("Подтягиваю список товаров (баркод -> chrtId) через Content API…")
        cache["barcode_to_chrt_id"] = wb_client.fetch_barcode_to_chrtid_map(
            settings.content_api_url, settings.wb_token
        )
    return cache["barcode_to_chrt_id"]


def get_all_known_barcodes(settings: config.Settings, cache: dict) -> list[str]:
    """Для обнуления, когда CSV отсутствует/пуст, нужен полный список
    товаров — его не взять из самого CSV (его и нет). Если Content API
    недоступен, подстраховываемся списком баркодов, которые хоть раз
    успешно отправляли в этом запуске (last_sent) — лучше обнулить то,
    что знаем, чем не обнулить вообще ничего."""
    try:
        return list(ensure_chrt_map_cached(settings, cache).keys())
    except Exception:
        log.exception("Content API недоступен для списка товаров, беру то, что уже отправляли раньше")
        return list(cache.get("last_sent", {}).keys())


def run_once(settings: config.Settings, status: SyncStatus, cache: dict) -> None:
    wait_for_stable_file(settings.stocks_csv_path)
    stocks, csv_warnings = stocks_module.read_stocks(settings.stocks_csv_path)

    if stocks is None:
        log.warning("stocks.csv отсутствует или пуст — обнуляю остатки по всем товарам")
        all_barcodes = get_all_known_barcodes(settings, cache)
        if not all_barcodes:
            log.error("Не знаю ни одного товара, чтобы его обнулить — пропускаю этот проход")
            return
        stocks = {barcode: 0 for barcode in all_barcodes}

    for w in csv_warnings:
        log.warning(w)

    chrt_map: dict[str, int] = {}
    if settings.stock_id_field == "chrtId":
        try:
            chrt_map = ensure_chrt_map_cached(settings, cache)
        except Exception:
            log.exception("Не удалось получить соответствие баркод -> chrtId, пропускаю этот проход")
            return

    last_sent: dict[str, int] = cache.setdefault("last_sent", {})
    to_send = {b: a for b, a in stocks.items() if last_sent.get(b) != a}
    skipped_unchanged = len(stocks) - len(to_send)
    if skipped_unchanged:
        log.info("Без изменений с прошлой успешной отправки, не шлю повторно: %d", skipped_unchanged)

    results = []
    with ThreadPoolExecutor(max_workers=settings.max_concurrent_requests) as pool:
        futures = {
            pool.submit(
                wb_client.update_stock,
                settings.marketplace_api_url,
                settings.wb_token,
                settings.warehouse_id,
                barcode,
                amount,
                settings.stock_id_field,
                chrt_map.get(barcode),
            ): barcode
            for barcode, amount in to_send.items()
        }
        for future in as_completed(futures):
            results.append(future.result())

    updated = [r for r in results if r.ok]
    failed = [{"barcode": r.barcode, "reason": r.detail} for r in results if not r.ok]
    for r in updated:
        last_sent[r.barcode] = stocks[r.barcode]

    log.info(
        "Проход завершён: всего %d, отправлено %d, успешно %d, не прошло %d, без изменений %d",
        len(stocks), len(to_send), len(updated), len(failed), skipped_unchanged,
    )
    status.update(total=len(stocks), updated=len(updated), failed=failed, csv_warnings=csv_warnings)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="один проход и выход, без цикла")
    args = parser.parse_args()

    settings = config.load_settings()
    setup_logging(settings.log_file)

    status = SyncStatus()
    cache: dict = {}

    app = make_app(status)
    server_thread = threading.Thread(
        target=lambda: app.run(
            host=settings.status_host, port=settings.status_port, use_reloader=False, threaded=True
        ),
        daemon=True,
    )
    server_thread.start()
    log.info("Страница статуса: http://%s:%s/", settings.status_host, settings.status_port)

    if args.once:
        run_once(settings, status, cache)
        log.info("Готово (--once). Страница статуса остаётся доступна, нажми Ctrl+C для выхода.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        return

    while True:
        start = time.monotonic()
        try:
            run_once(settings, status, cache)
        except Exception:
            log.exception("Ошибка в проходе синхронизации")
        elapsed = time.monotonic() - start
        time.sleep(max(0.0, settings.poll_interval_seconds - elapsed))


if __name__ == "__main__":
    main()
