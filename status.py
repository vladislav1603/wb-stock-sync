"""
Маленькая страница статуса: когда был последний проход, сколько товаров
обновлено и что не прошло. Данные хранятся прямо в памяти процесса — сервис
не настолько большой, чтобы тащить ради этого базу данных.

SyncStatus обновляется из главного цикла (main.py) в одном потоке, а читается
Flask-ом в другом — поэтому все изменения защищены Lock-ом.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime

from flask import Flask, jsonify, render_template_string


@dataclass
class SyncStatus:
    last_run_at: datetime | None = None
    total_products: int = 0
    updated_count: int = 0
    failed: list[dict] = field(default_factory=list)
    csv_warnings: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def update(self, total: int, updated: int, failed: list[dict], csv_warnings: list[str]) -> None:
        with self._lock:
            self.last_run_at = datetime.now()
            self.total_products = total
            self.updated_count = updated
            self.failed = failed
            self.csv_warnings = csv_warnings

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
                "total_products": self.total_products,
                "updated_count": self.updated_count,
                "failed_count": len(self.failed),
                "failed": self.failed,
                "csv_warnings": self.csv_warnings,
            }


PAGE = """
<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>Статус синхронизации остатков WB</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 720px; margin: 2rem auto; }
    .ok { color: #1a7f37; }
    .bad { color: #b42318; }
    table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
    td, th { border: 1px solid #ddd; padding: 6px 10px; text-align: left; font-size: 0.9rem; }
  </style>
</head>
<body>
  <h1>Синхронизация остатков с Wildberries</h1>
  {% if s.last_run_at %}
    <p>Последний проход: <b>{{ s.last_run_at }}</b></p>
    <p>Всего товаров в проходе: <b>{{ s.total_products }}</b></p>
    <p class="ok">Обновлено успешно: <b>{{ s.updated_count }}</b></p>
    <p class="bad">Не прошло: <b>{{ s.failed_count }}</b></p>
    {% if s.failed %}
      <table>
        <tr><th>Баркод</th><th>Причина</th></tr>
        {% for item in s.failed %}
          <tr><td>{{ item.barcode }}</td><td>{{ item.reason }}</td></tr>
        {% endfor %}
      </table>
    {% endif %}
    {% if s.csv_warnings %}
      <h3>Предупреждения при чтении CSV в этом проходе</h3>
      <ul>{% for w in s.csv_warnings %}<li>{{ w }}</li>{% endfor %}</ul>
    {% endif %}
  {% else %}
    <p>Ещё ни одного прохода не было.</p>
  {% endif %}
  <p><a href="/status.json">/status.json</a> — то же самое в JSON</p>
</body>
</html>
"""


def make_app(status: SyncStatus) -> Flask:
    app = Flask(__name__)

    @app.route("/")
    def index():
        return render_template_string(PAGE, s=status.snapshot())

    @app.route("/status.json")
    def status_json():
        return jsonify(status.snapshot())

    return app
