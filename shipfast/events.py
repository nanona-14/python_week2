"""T5–T6: tracking events and delivery metrics."""
from __future__ import annotations

import json
import pathlib
import re

import pandas as pd

from .parsing import parse_datetime

REQUIRED_FIELDS = ("event_id", "shipment_id", "type", "ts")
VALID_EVENT_TYPES = {"picked_up", "in_transit", "out_for_delivery", "failed_attempt", "delivered"}
TZ_SUFFIX_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    """T5. Read every *.jsonl file in folder -> (events DataFrame, stats dict)."""
    folder_path = pathlib.Path(folder)
    jsonl_files = sorted(
        (p for p in folder_path.iterdir() if p.is_file() and p.suffix.lower() == ".jsonl"),
        key=lambda p: p.name,
    )

    stats = {
        "files": len(jsonl_files),
        "lines": 0,
        "bad_lines": 0,
        "duplicates": 0,
        "events": 0,
    }

    seen_event_ids: set[str] = set()
    records: list[dict] = []

    for file_path in jsonl_files:
        with file_path.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    # Пустые строки пропускаем и не учитываем в статистике
                    continue

                stats["lines"] += 1

                # 1. Проверка валидности JSON и того, что это объект (dict)
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    stats["bad_lines"] += 1
                    continue

                if not isinstance(obj, dict):
                    stats["bad_lines"] += 1
                    continue

                # 2. Проверка наличия всех 4 обязательных полей и их непустоты
                if any(field not in obj or obj[field] is None or str(obj[field]).strip() == "" for field in REQUIRED_FIELDS):
                    stats["bad_lines"] += 1
                    continue

                event_id = str(obj["event_id"]).strip()
                shipment_id = str(obj["shipment_id"]).strip()
                event_type = str(obj["type"]).strip()
                ts_raw = obj["ts"]

                # Проверка типа события и наличия таймзоны у ts (по DATASET.md §3)
                if event_type not in VALID_EVENT_TYPES or not isinstance(ts_raw, str):
                    stats["bad_lines"] += 1
                    continue

                ts_str = ts_raw.strip()
                if not TZ_SUFFIX_RE.search(ts_str):
                    stats["bad_lines"] += 1
                    continue

                try:
                    ts_dt = parse_datetime(ts_str)
                except ValueError:
                    stats["bad_lines"] += 1
                    continue

                if ts_dt is None:
                    stats["bad_lines"] += 1
                    continue

                # 3. Дедупликация по event_id (сохраняем первое вхождение)
                if event_id in seen_event_ids:
                    stats["duplicates"] += 1
                    continue

                seen_event_ids.add(event_id)
                records.append({
                    "event_id": event_id,
                    "shipment_id": shipment_id,
                    "type": event_type,
                    "ts": ts_dt,
                })

    if records:
        events_df = pd.DataFrame(records, columns=["event_id", "shipment_id", "type", "ts"])
        events_df = events_df.sort_values(["ts", "event_id"], kind="mergesort").reset_index(drop=True)
    else:
        events_df = pd.DataFrame(columns=["event_id", "shipment_id", "type", "ts"])

    stats["events"] = len(events_df)
    return events_df, stats


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """T6. One row per clean shipment: shipment_id, delivered_at, transit_hours, on_time."""
    columns = ["shipment_id", "delivered_at", "transit_hours", "on_time"]
    if clean.empty:
        return pd.DataFrame(columns=columns)

    # Собираем все события со статусом 'delivered' по каждому shipment_id
    delivered_by_shipment: dict[str, list] = {}
    if not events.empty:
        delivered_events = events[events["type"] == "delivered"]
        for row in delivered_events[["shipment_id", "ts"]].itertuples(index=False):
            delivered_by_shipment.setdefault(row.shipment_id, []).append(row.ts)

    # Сортируем времена доставки для каждого отправления по возрастанию
    for sid in delivered_by_shipment:
        delivered_by_shipment[sid].sort()

    clean_sorted = clean.sort_values("shipment_id", kind="mergesort")
    metrics_rows: list[dict] = []

    for row in clean_sorted.itertuples(index=False):
        sid = row.shipment_id
        status = row.status
        created_at = row.created_at
        promised_date = row.promised_date

        delivered_at = None
        transit_hours = None
        on_time = None

        # Если статус cancelled, delivered_at всегда None независимо от событий
        if status != "cancelled":
            candidates = delivered_by_shipment.get(sid, [])
            for ts in candidates:
                # Игнорируем события, произошедшие раньше created_at (сбой часов трекера)
                if ts >= created_at:
                    delivered_at = ts
                    break

        if delivered_at is not None:
            diff_seconds = (delivered_at - created_at).total_seconds()
            transit_hours = round(diff_seconds / 3600.0, 2)

            if promised_date is not None and not pd.isna(promised_date):
                on_time = bool(delivered_at.date() <= promised_date)

        metrics_rows.append({
            "shipment_id": sid,
            "delivered_at": delivered_at,
            "transit_hours": transit_hours,
            "on_time": on_time,
        })

    return pd.DataFrame(metrics_rows, columns=columns)
