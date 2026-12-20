"""T4: shipment cleaning."""
from __future__ import annotations

import json
import pathlib
from decimal import Decimal

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]

VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}


def load_reference(data_dir) -> tuple[list[dict], dict]:
    """Given: returns (carriers, cities) from carriers.json and cities.json."""
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    """Given: every column as a string, empty cells as "" (not NaN)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def _normalize_status(raw_status: str) -> str | None:
    s = raw_status.strip().lower().replace("-", "_").replace(" ", "_")
    if s == "canceled":
        s = "cancelled"
    return s if s in VALID_STATUSES else None


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """T4. Returns (clean, rejects). See TASKS.md for the exact rules, columns and order."""
    if raw.empty:
        clean_empty = pd.DataFrame(columns=CLEAN_COLUMNS)
        rejects_empty = pd.DataFrame(columns=["row", "shipment_id", "reason"])
        return clean_empty, rejects_empty

    # Подготовка справочников:
    # 1. Множество допустимых кодов перевозчиков (включая неактивных)
    valid_carriers = {c["code"].strip().upper() for c in carriers if "code" in c}

    # 2. Словарь городов: ключ = alias.strip().casefold(), значение = каноническое имя
    city_lookup: dict[str, str] = {}
    for canonical, aliases in cities.items():
        city_lookup[canonical.strip().casefold()] = canonical
        for alias in aliases:
            city_lookup[alias.strip().casefold()] = canonical

    rejects_list: list[dict] = []
    valid_id_rows: list[dict] = []

    # Шаг 1: отсеиваем строки без shipment_id (нумерация с 1)
    for idx, row in enumerate(raw.to_dict(orient="records"), start=1):
        sid = str(row.get("shipment_id", "")).strip()
        if not sid:
            rejects_list.append({"row": idx, "shipment_id": "", "reason": "MISSING_ID"})
            continue

        row_copy = dict(row)
        row_copy["_row_num"] = idx
        row_copy["_sid"] = sid
        row_copy["_updated_dt"] = parse_datetime(row.get("updated_at", ""))
        valid_id_rows.append(row_copy)

    # Шаг 2: оставляем только последнюю версию по каждому shipment_id
    # При совпадении updated_at побеждает более поздняя строка в файле (_row_num больше)
    latest_by_id: dict[str, dict] = {}
    for r in valid_id_rows:
        sid = r["_sid"]
        prev = latest_by_id.get(sid)
        if prev is None:
            latest_by_id[sid] = r
        else:
            if (r["_updated_dt"], r["_row_num"]) > (prev["_updated_dt"], prev["_row_num"]):
                latest_by_id[sid] = r

    clean_list: list[dict] = []

    # Шаг 3: валидация оставленных версий строго в порядке приоритета ошибок
    for sid, r in latest_by_id.items():
        row_num = r["_row_num"]

        # 1. BAD_DATE: created_at обязателен и валиден; promised_date опционален, но если есть — должен быть валиден
        try:
            created_at = parse_datetime(r.get("created_at", ""))
            promised_date = parse_date(r.get("promised_date", ""))
        except ValueError:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_DATE"})
            continue

        if created_at is None:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_DATE"})
            continue

        # 2. BAD_WEIGHT: не пустой, парсится и > 0
        try:
            weight_kg = parse_weight(r.get("weight_kg", ""))
        except ValueError:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue

        if weight_kg is None or weight_kg <= 0:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue

        # 3. BAD_COST: не пустой, парсится и > 0
        try:
            cost = parse_amount(r.get("cost", ""))
        except ValueError:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_COST"})
            continue

        if cost is None or cost <= Decimal("0"):
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_COST"})
            continue

        # 4. UNKNOWN_CARRIER
        carrier_code = str(r.get("carrier_code", "")).strip().upper()
        if carrier_code not in valid_carriers:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "UNKNOWN_CARRIER"})
            continue

        # 5. UNKNOWN_CITY (проверяем и origin_city, и dest_city)
        origin_raw = str(r.get("origin_city", "")).strip().casefold()
        dest_raw = str(r.get("dest_city", "")).strip().casefold()
        origin_city = city_lookup.get(origin_raw)
        dest_city = city_lookup.get(dest_raw)
        if origin_city is None or dest_city is None:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "UNKNOWN_CITY"})
            continue

        # 6. BAD_STATUS
        status = _normalize_status(str(r.get("status", "")))
        if status is None:
            rejects_list.append({"row": row_num, "shipment_id": sid, "reason": "BAD_STATUS"})
            continue

        # Нормализация необязательных и вспомогательных полей
        customer_phone = normalize_phone(r.get("customer_phone", ""))
        currency = str(r.get("currency", "")).strip().upper()

        clean_list.append({
            "shipment_id": sid,
            "customer_phone": customer_phone,
            "carrier_code": carrier_code,
            "origin_city": origin_city,
            "dest_city": dest_city,
            "created_at": created_at,
            "promised_date": promised_date,
            "weight_kg": weight_kg,
            "cost": cost,
            "currency": currency,
            "status": status,
            "updated_at": r["_updated_dt"],
        })

    # Формирование итоговых DataFrame и сортировка
    if clean_list:
        clean_df = pd.DataFrame(clean_list, columns=CLEAN_COLUMNS)
        clean_df = clean_df.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    else:
        clean_df = pd.DataFrame(columns=CLEAN_COLUMNS)

    if rejects_list:
        rejects_df = pd.DataFrame(rejects_list, columns=["row", "shipment_id", "reason"])
        rejects_df["row"] = rejects_df["row"].astype(int)
        rejects_df = rejects_df.sort_values("row", kind="mergesort").reset_index(drop=True)
    else:
        rejects_df = pd.DataFrame(columns=["row", "shipment_id", "reason"])

    return clean_df, rejects_df
