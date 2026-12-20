"""T10: the pipeline.

    python -m shipfast.main --data data --out out --api-url http://localhost:8000 --api-key dev-key [--dsn ...]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import pandas as pd

from .api import ApiClient
from .cleaning import clean_shipments, load_reference, read_shipments
from .events import delivery_metrics, read_events
from .load import load_shipments
from .report import carrier_report


def _fmt_dt(val) -> str:
    if pd.isna(val) or val is None:
        return ""
    return val.strftime("%Y-%m-%d %H:%M:%S")


def _fmt_date(val) -> str:
    if pd.isna(val) or val is None:
        return ""
    return val.strftime("%Y-%m-%d")


def _fmt_float(val, decimals: int) -> str:
    if pd.isna(val) or val is None:
        return ""
    return f"{float(val):.{decimals}f}"


def _fmt_bool(val) -> str:
    if pd.isna(val) or val is None:
        return ""
    return "true" if bool(val) else "false"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn", help="optional: also load the clean shipments into PostgreSQL")
    a = ap.parse_args(argv)

    data_dir = pathlib.Path(a.data)
    out_dir = pathlib.Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Читаем справочники и сырые отправления, выполняем очистку (T4)
    carriers, cities = load_reference(data_dir)
    raw = read_shipments(data_dir / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)

    # 2. Читаем трекинг-события (T5) и считаем метрики доставки (T6)
    events, event_stats = read_events(data_dir / "events")
    metrics = delivery_metrics(clean, events)

    # 3. Запрашиваем курсы валют и строим отчёт по перевозчикам (T7, T8)
    client = ApiClient(base_url=a.api_url, api_key=a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)

    # 4. Скачиваем всех клиентов (T7)
    customers = client.get_all_customers()

    # 5. Если передан --dsn, загружаем очищенные отправления в PostgreSQL (T9)
    if a.dsn:
        load_shipments(clean, a.dsn)

    # 6. Записываем 5 выходных файлов строго по форматам из TASKS.md
    clean_out = clean.copy()
    if not clean_out.empty:
        clean_out["customer_phone"] = clean_out["customer_phone"].fillna("")
        clean_out["created_at"] = clean_out["created_at"].map(_fmt_dt)
        clean_out["promised_date"] = clean_out["promised_date"].map(_fmt_date)
        clean_out["weight_kg"] = clean_out["weight_kg"].map(lambda v: _fmt_float(v, 3))
        clean_out["cost"] = clean_out["cost"].map(lambda v: _fmt_float(v, 2))
        clean_out["updated_at"] = clean_out["updated_at"].map(_fmt_dt)
    clean_out.to_csv(out_dir / "clean_shipments.csv", index=False, encoding="utf-8")

    rejects.to_csv(out_dir / "rejects.csv", index=False, encoding="utf-8")

    metrics_out = metrics.copy()
    if not metrics_out.empty:
        metrics_out["delivered_at"] = metrics_out["delivered_at"].map(_fmt_dt)
        metrics_out["transit_hours"] = metrics_out["transit_hours"].map(lambda v: _fmt_float(v, 2))
        metrics_out["on_time"] = metrics_out["on_time"].map(_fmt_bool)
    metrics_out.to_csv(out_dir / "delivery_metrics.csv", index=False, encoding="utf-8")

    report_out = report.copy()
    if not report_out.empty:
        report_out["on_time_rate"] = report_out["on_time_rate"].map(lambda v: _fmt_float(v, 4))
        report_out["avg_transit_hours"] = report_out["avg_transit_hours"].map(lambda v: _fmt_float(v, 2))
        report_out["revenue_usd"] = report_out["revenue_usd"].map(lambda v: _fmt_float(v, 2))
    report_out.to_csv(out_dir / "carrier_report.csv", index=False, encoding="utf-8")

    rejects_by_reason = {
        str(reason): int(count)
        for reason, count in rejects["reason"].value_counts().items()
    }

    summary = {
        "rows_read": int(len(raw)),
        "clean": int(len(clean)),
        "rejected": int(len(rejects)),
        "rejects_by_reason": rejects_by_reason,
        "events": event_stats,
        "customers": int(len(customers)),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
