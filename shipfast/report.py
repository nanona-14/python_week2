"""T8: carrier report."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

import pandas as pd

REPORT_COLUMNS = ["carrier_code", "carrier_name", "shipments", "delivered", "on_time_rate",
                  "avg_transit_hours", "revenue_usd"]


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    """T8. One row per carrier in carriers.json, sorted by carrier_code. get_rate(date, currency) -> float."""
    # Собираем справочник всех перевозчиков из carriers.json (включая тех, у кого 0 отправлений)
    carrier_map: dict[str, str] = {}
    for c in carriers:
        code = str(c["code"]).strip().upper()
        carrier_map[code] = str(c["name"])

    # Исключаем отменённые отправления (cancelled) из расчёта всех метрик
    if clean.empty:
        active_clean = clean.copy()
    else:
        active_clean = clean[clean["status"] != "cancelled"].copy()

    # Объединяем очищенные отправления с метриками доставки по shipment_id
    if not active_clean.empty:
        merged = pd.merge(active_clean, metrics, on="shipment_id", how="left")
    else:
        merged = pd.DataFrame(columns=list(clean.columns) + ["delivered_at", "transit_hours", "on_time"])

    # Группируем данные по carrier_code для быстрого доступа
    grouped = dict(tuple(merged.groupby("carrier_code"))) if not merged.empty else {}

    rows: list[dict] = []
    for code in sorted(carrier_map.keys()):
        name = carrier_map[code]
        df_c = grouped.get(code)

        if df_c is None or df_c.empty:
            rows.append({
                "carrier_code": code,
                "carrier_name": name,
                "shipments": 0,
                "delivered": 0,
                "on_time_rate": None,
                "avg_transit_hours": None,
                "revenue_usd": 0.0,
            })
            continue

        shipments_count = int(len(df_c))

        # Доставленными считаются отправления, у которых заполнено delivered_at
        delivered_mask = df_c["delivered_at"].notna()
        delivered_count = int(delivered_mask.sum())

        # on_time_rate: доля вовремя доставленных среди всех, где on_time не None
        on_time_series = df_c["on_time"].dropna()
        if len(on_time_series) > 0:
            on_time_true = int(on_time_series.astype(bool).sum())
            on_time_rate = round(on_time_true / len(on_time_series), 4)
        else:
            on_time_rate = None

        # avg_transit_hours: среднее transit_hours среди доставленных отправлений
        transit_series = df_c.loc[delivered_mask, "transit_hours"].dropna()
        if len(transit_series) > 0:
            avg_transit_hours = round(float(transit_series.astype(float).mean()), 2)
        else:
            avg_transit_hours = None

        # revenue_usd: сумма (cost / get_rate(created_at.date(), currency))
        total_usd = Decimal("0")
        for r in df_c[["cost", "currency", "created_at"]].itertuples(index=False):
            rate = Decimal(str(get_rate(r.created_at.date(), r.currency)))
            cost_dec = r.cost if isinstance(r.cost, Decimal) else Decimal(str(r.cost))
            total_usd += cost_dec / rate

        revenue_usd = float(total_usd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

        rows.append({
            "carrier_code": code,
            "carrier_name": name,
            "shipments": shipments_count,
            "delivered": delivered_count,
            "on_time_rate": on_time_rate,
            "avg_transit_hours": avg_transit_hours,
            "revenue_usd": revenue_usd,
        })

    return pd.DataFrame(rows, columns=REPORT_COLUMNS)
