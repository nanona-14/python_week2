import datetime as dt
from decimal import Decimal
import pandas as pd
import pytest

from shipfast.api import ApiClient, ApiError
from shipfast.cleaning import clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.report import carrier_report


def test_clean_shipments_dedup_and_rejects():
    carriers = [{"code": "SWF", "name": "Swift", "active": False}]
    cities = {"Tashkent": ["toshkent", "ТАШКЕНТ"], "Bukhara": []}
    raw = pd.DataFrame([
        {
            "shipment_id": "", "customer_phone": "", "carrier_code": "SWF",
            "origin_city": "Tashkent", "dest_city": "Bukhara", "created_at": "2026-11-01 10:00",
            "promised_date": "", "weight_kg": "1.5", "cost": "100", "currency": "USD",
            "status": "created", "updated_at": "2026-11-01 10:00:00",
        },
        {
            "shipment_id": "SF-1", "customer_phone": "90 123-45-67", "carrier_code": "swf",
            "origin_city": "toshkent", "dest_city": "Bukhara", "created_at": "2026-11-01 10:00",
            "promised_date": "03.11.2026", "weight_kg": "1500g", "cost": "$12.50", "currency": "usd",
            "status": "Canceled", "updated_at": "2026-11-01 12:00:00",
        },
        {
            "shipment_id": "SF-1", "customer_phone": "8 90 123 45 67", "carrier_code": "SWF",
            "origin_city": "ТАШКЕНТ", "dest_city": "Bukhara", "created_at": "2026-11-01 10:00",
            "promised_date": "2026-11-03", "weight_kg": "2,5 kg", "cost": "1 250,50", "currency": "USD",
            "status": "in-transit", "updated_at": "2026-11-01 12:00:00",
        },
    ])
    clean, rejects = clean_shipments(raw, carriers, cities)
    assert len(rejects) == 1
    assert rejects.iloc[0]["reason"] == "MISSING_ID"
    assert len(clean) == 1
    row = clean.iloc[0]
    assert row["shipment_id"] == "SF-1"
    assert row["customer_phone"] == "+998901234567"
    assert row["origin_city"] == "Tashkent"
    assert row["weight_kg"] == 2.5
    assert row["cost"] == Decimal("1250.50")
    assert row["status"] == "in_transit"


def test_events_and_metrics(tmp_path):
    f1 = tmp_path / "2026-11-01.jsonl"
    f1.write_text(
        '\n'
        'broken json\n'
        '{"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T07:00:00+03:00"}\n'
        '{"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T12:30:00+05:00"}\n'
        '{"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T13:00:00+05:00"}\n',
        encoding="utf-8",
    )
    events, stats = read_events(tmp_path)
    assert stats == {"files": 1, "lines": 4, "bad_lines": 1, "duplicates": 1, "events": 2}

    clean = pd.DataFrame([{
        "shipment_id": "SF-1",
        "created_at": dt.datetime(2026, 11, 1, 10, 0),
        "promised_date": dt.date(2026, 11, 1),
        "status": "in_transit",
    }])
    metrics = delivery_metrics(clean, events)
    assert metrics.iloc[0]["delivered_at"] == dt.datetime(2026, 11, 1, 12, 30)
    assert metrics.iloc[0]["transit_hours"] == 2.5
    assert bool(metrics.iloc[0]["on_time"]) is True
