"""
Чтение файла остатков (stocks.csv), который раз в минуту кладёт складская
программа. Формат: "баркод;остаток", первая строка — заголовок.

На реальном примере выгрузки (3038 строк) нашлись такие случаи, под которые
функция ниже рассчитана:
  - отрицательный остаток ("-3")           -> считаем нулём
  - остаток не число ("н/д", "12,5", "")   -> строку пропускаем целиком
  - повторяющийся баркод                    -> остаётся последнее значение
"""

from __future__ import annotations

import csv
import os


def read_stocks(path: str) -> tuple[dict[str, int] | None, list[str]]:
    """
    Возвращает (stocks, warnings).

    stocks is None  -> файла нет, ИЛИ он пустой, ИЛИ в нём нет ни одной строки
                        с данными (только заголовок или вообще ничего).
                        Это ровно тот случай из ТЗ "если файла нет или он
                        пустой" — вызывающий код должен обнулить остатки
                        по всем товарам.
    stocks is dict  -> файл реально содержал данные. Словарь может быть
                        пустым только если абсолютно все строки оказались
                        битыми — это уже не "файла нет", а "файл сломан",
                        поэтому ничего целиком не обнуляем, просто не из
                        чего обновлять в этот проход.

    warnings — человекочитаемые предупреждения о пропущенных/обрезанных
    строках, для лога и страницы статуса.
    """
    if not os.path.exists(path):
        return None, []

    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f, delimiter=";"))

    data_rows = rows[1:]  # пропускаем заголовок "баркод;остаток"
    if not data_rows:
        return None, []

    stocks: dict[str, int] = {}
    warnings: list[str] = []

    for row in data_rows:
        if not row or not any(cell.strip() for cell in row):
            continue  # пустая строка (например, хвост файла)

        if len(row) != 2:
            warnings.append(f"строка с неожиданным числом колонок: {row!r}")
            continue

        barcode = row[0].strip()
        raw_amount = row[1].strip()

        if not barcode:
            warnings.append(f"строка с пустым баркодом пропущена: {row!r}")
            continue

        try:
            amount = int(raw_amount)
        except ValueError:
            warnings.append(
                f"баркод {barcode}: остаток '{raw_amount}' не похож на целое "
                f"число — товар в этом проходе не трогаем"
            )
            continue

        if amount < 0:
            warnings.append(
                f"баркод {barcode}: отрицательный остаток {amount}, считаю 0"
            )
            amount = 0

        stocks[barcode] = amount  # при повторе баркода остаётся последнее

    return stocks, warnings
