"""T1–T3: parsing helpers. Rules: TASKS.md and DATASET.md."""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TASHKENT_TZ = dt.timezone(dt.timedelta(hours=5))
EMPTY_TOKENS = {"", "-", "n/a", "na", "null", "none"}


def parse_amount(value) -> Decimal | None:
    """T1. A money string (or int/Decimal) -> Decimal with exactly 2 decimals, None if empty, ValueError if invalid."""
    if value is None or isinstance(value, bool):
        if value is None:
            return None
        raise ValueError(f"Invalid amount: {value!r}")

    if isinstance(value, (int, Decimal)):
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError(f"Non-finite Decimal: {value!r}")
        d = Decimal(value)
        if d.as_tuple().exponent < -2:
            raise ValueError(f"More than 2 decimal places: {value!r}")
        return d.quantize(Decimal("0.01"))

    if not isinstance(value, str):
        raise ValueError(f"Unsupported type for amount: {type(value)}")

    raw = value.strip()
    if raw.casefold() in EMPTY_TOKENS:
        return None

    # Удаляем пробелы (включая неразрывные U+00A0, U+202F, U+2009), знак $ и названия валют
    cleaned = re.sub(r"[\s\u00a0\u202f\u2009]+", "", raw)
    cleaned = re.sub(r"(?i)(so'm|som|uzs|usd|kzt|\$)", "", cleaned)

    if not cleaned or cleaned in {"+", "-"}:
        raise ValueError(f"Invalid amount after cleaning: {value!r}")

    sign = ""
    if cleaned[0] in "+-":
        if cleaned[0] == "-":
            sign = "-"
        cleaned = cleaned[1:]

    if not cleaned or not re.fullmatch(r"[0-9.,]+", cleaned):
        raise ValueError(f"Invalid characters in amount: {value!r}")

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        # Последний разделитель — десятичный, второй — разделитель тысяч
        last_dot = cleaned.rfind(".")
        last_comma = cleaned.rfind(",")
        dec_sep = "." if last_dot > last_comma else ","
        thou_sep = "," if dec_sep == "." else "."

        if cleaned.count(dec_sep) > 1:
            raise ValueError(f"Multiple decimal separators: {value!r}")

        int_part, dec_part = cleaned.split(dec_sep)
        if not int_part or len(dec_part) not in (1, 2) or not dec_part.isdigit():
            raise ValueError(f"Invalid decimal part: {value!r}")

        # Проверка группировки тысяч (первая группа 1-3 цифры, остальные ровно по 3)
        groups = int_part.split(thou_sep)
        if not (1 <= len(groups[0]) <= 3 and groups[0].isdigit()):
            raise ValueError(f"Invalid thousands grouping: {value!r}")
        for g in groups[1:]:
            if not (len(g) == 3 and g.isdigit()):
                raise ValueError(f"Invalid thousands grouping: {value!r}")

        normalized = f"{sign}{''.join(groups)}.{dec_part}"

    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        count = cleaned.count(sep)

        if count == 1:
            left, right = cleaned.split(sep)
            if not left or not left.isdigit() or not right.isdigit():
                raise ValueError(f"Invalid number format: {value!r}")

            if len(right) in (1, 2):
                # Десятичный разделитель (например, 12,50 или 12.5)
                normalized = f"{sign}{left}.{right}"
            elif len(right) == 3 and 1 <= len(left) <= 3:
                # Разделитель тысяч (например, 125,000)
                normalized = f"{sign}{left}{right}"
            else:
                # Более 2 знаков после точки или неверная группировка
                raise ValueError(f"Ambiguous or invalid separator usage: {value!r}")
        else:
            # Несколько одинаковых разделителей -> разделитель тысяч (1.250.000)
            groups = cleaned.split(sep)
            if not (1 <= len(groups[0]) <= 3 and groups[0].isdigit()):
                raise ValueError(f"Invalid thousands grouping: {value!r}")
            for g in groups[1:]:
                if not (len(g) == 3 and g.isdigit()):
                    raise ValueError(f"Invalid thousands grouping: {value!r}")
            normalized = f"{sign}{''.join(groups)}"
    else:
        if not cleaned.isdigit():
            raise ValueError(f"Invalid digits: {value!r}")
        normalized = f"{sign}{cleaned}"

    try:
        result = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"Decimal conversion failed: {value!r}") from exc

    return result.quantize(Decimal("0.01"))


def parse_datetime(value) -> dt.datetime | None:
    """T2. Any supported timestamp -> NAIVE datetime in Tashkent local time (UTC+5). None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            return value.astimezone(TASHKENT_TZ).replace(tzinfo=None)
        return value
    if not isinstance(value, str):
        raise ValueError(f"Unsupported datetime type: {type(value)}")

    s = value.strip()
    if not s:
        return None

    # 1. Unix epoch в секундах (9–11 цифр)
    if re.fullmatch(r"\d{9,11}", s):
        ts = int(s)
        return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).astimezone(TASHKENT_TZ).replace(tzinfo=None)

    # 2. ISO-форматы с таймзоной (Z или +HH:MM / -HH:MM)
    # Проверяем наличие суффикса таймзоны в конце строки
    if re.search(r"(Z|[+-]\d{2}:?\d{2})$", s, re.IGNORECASE):
        iso_str = s.replace(" ", "T")
        if iso_str[-1] in ("Z", "z"):
            iso_str = iso_str[:-1] + "+00:00"
        try:
            parsed = dt.datetime.fromisoformat(iso_str)
            if parsed.tzinfo is not None:
                return parsed.astimezone(TASHKENT_TZ).replace(tzinfo=None)
        except ValueError as exc:
            raise ValueError(f"Invalid timezone datetime: {value!r}") from exc

    # 3. Локальные форматы времени Ташкента (обязательно должна быть дата И время)
    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
    )
    for fmt in formats:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue

    raise ValueError(f"Unrecognized datetime format: {value!r}")


def parse_date(value) -> dt.date | None:
    """T2. YYYY-MM-DD, DD.MM.YYYY or MM/DD/YYYY -> date. None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"Unsupported date type: {type(value)}")

    s = value.strip()
    if not s:
        return None

    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Invalid date format: {value!r}")


def parse_weight(value) -> float | None:
    """T3. '1.5', '1,5', '2.25 kg', '1500g' -> kilograms rounded to 3 decimals. None if empty."""
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        val = Decimal(str(value))
        if not val.is_finite():
            raise ValueError(f"Invalid numeric weight: {value!r}")
        return float(val.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))

    if not isinstance(value, str):
        raise ValueError(f"Unsupported weight type: {type(value)}")

    s = value.strip()
    if not s:
        return None

    match = re.fullmatch(r"([+-]?\d+(?:[.,]\d+)?)\s*(kg|g)?", s, re.IGNORECASE)
    if not match:
        raise ValueError(f"Invalid weight format: {value!r}")

    num_str, unit = match.groups()
    num = Decimal(num_str.replace(",", "."))

    if unit and unit.casefold() == "g":
        num = num / Decimal("1000")

    return float(num.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def normalize_phone(value) -> str | None:
    """T3. Any Uzbek phone spelling -> '+998XXXXXXXXX', or None if it isn't a valid Uzbek number."""
    if value is None or not isinstance(value, str):
        return None

    digits = re.sub(r"\D", "", value)

    if len(digits) == 12 and digits.startswith("998"):
        return f"+{digits}"
    if len(digits) == 9:
        return f"+998{digits}"
    if len(digits) == 10 and digits.startswith("8"):
        return f"+998{digits[1:]}"

    return None
