"""T7: client for the ShipFast partner API (mock_api/server.py)."""
from __future__ import annotations

import datetime as dt
import time

import requests

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class ApiError(Exception):
    """Raised for API failures. `status` is the HTTP status code, or None for a timeout/connection error."""

    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        """Keep every argument. Always wait with self.sleep (never time.sleep directly): tests replace it."""
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.session = requests.Session()
        self._rates_cache: dict[dt.date, dict] = {}

    def get_json(self, path, params=None):
        """GET base_url + path with retries. Returns the parsed JSON body."""
        clean_path = path if path.startswith("/") else f"/{path}"
        url = f"{self.base_url}{clean_path}"
        headers = {"X-API-Key": self.api_key}

        last_status = None
        last_message = ""

        # Всего max_retries + 1 попытка (k = 0 — первая попытка, далее ретраи 0..max_retries-1)
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_status = None
                last_message = str(exc)
                if attempt < self.max_retries:
                    wait_seconds = self.backoff * (2 ** attempt)
                    self.sleep(wait_seconds)
                    continue
                raise ApiError(None, last_message) from exc

            if resp.status_code == 200:
                return resp.json()

            if resp.status_code in RETRYABLE_STATUSES:
                last_status = resp.status_code
                last_message = resp.text[:200]
                if attempt < self.max_retries:
                    retry_after = resp.headers.get("Retry-After")
                    wait_seconds = None
                    if retry_after is not None:
                        try:
                            wait_seconds = float(retry_after)
                        except ValueError:
                            wait_seconds = None
                    if wait_seconds is None:
                        wait_seconds = self.backoff * (2 ** attempt)
                    self.sleep(wait_seconds)
                    continue
                raise ApiError(last_status, last_message)

            # Любой другой статус (401, 404 и т.д.) — ошибка сразу, без повторов
            raise ApiError(resp.status_code, resp.text[:200])

        raise ApiError(last_status, last_message)

    def get_rates(self, day: dt.date) -> dict:
        """Rates for `day` (or the closest earlier day that has rates, at most 7 days back). Cached."""
        if isinstance(day, dt.datetime):
            day = day.date()

        if day in self._rates_cache:
            return self._rates_cache[day]

        for offset in range(8):  # 0 (сам день) .. 7 дней назад
            candidate_day = day - dt.timedelta(days=offset)
            if candidate_day in self._rates_cache:
                rates = self._rates_cache[candidate_day]
                self._rates_cache[day] = rates
                return rates

            try:
                data = self.get_json("/rates", params={"date": candidate_day.isoformat()})
            except ApiError as exc:
                if exc.status == 404:
                    continue
                raise

            rates = data["rates"]
            self._rates_cache[candidate_day] = rates
            self._rates_cache[day] = rates
            return rates

        raise ApiError(404, f"No rates found for {day.isoformat()} or 7 prior days")

    def get_rate(self, day: dt.date, currency: str) -> float:
        """Units of `currency` per 1 USD on `day`. USD is always 1.0 (no request)."""
        curr = currency.strip().upper()
        if curr == "USD":
            return 1.0
        rates = self.get_rates(day)
        if curr not in rates:
            raise ValueError(f"Unknown currency {currency!r} for {day}")
        return float(rates[curr])

    def get_all_customers(self) -> list:
        """Every customer, following next_page until it is null."""
        customers: list = []
        page = 1
        while page is not None:
            data = self.get_json("/customers", params={"page": page})
            customers.extend(data.get("items", []))
            page = data.get("next_page")
        return customers
