"""Indicative, server-side fiat quotes only. Never used for accounting."""
from __future__ import annotations

import os
import threading
import time
from decimal import Decimal, InvalidOperation

import httpx

URL = 'https://api.coingecko.com/api/v3/simple/price?ids=zcash&vs_currencies=kzt&include_last_updated_at=true'
MAX_AGE = 1800


def valid_rate(raw) -> Decimal | None:
    try:
        rate = Decimal(str(raw))
    except InvalidOperation:
        return None
    return rate if rate.is_finite() and 0 < rate < 10**12 else None


class Rates:
    def __init__(self, ttl: float = 600.0, fixed_kzt: str | None = None, enabled: bool = True):
        self.ttl = ttl
        self.enabled = enabled
        self.fixed = fixed_kzt is not None
        self._kzt = valid_rate(fixed_kzt) if self.fixed else None
        self.updated_at: int | None = None
        self._next = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> Rates:
        return cls(fixed_kzt=os.environ.get('ADAL_KZT_PER_ZEC'), enabled=os.environ.get('ADAL_RATES') != 'off')

    def kzt_per_zec(self) -> Decimal | None:
        if not self.enabled:
            return None
        if self.fixed:
            return self._kzt
        if time.monotonic() >= self._next and self._lock.acquire(blocking=False):
            try:
                self._next = time.monotonic() + self.ttl
                response = httpx.get(URL, timeout=3, headers={'User-Agent': 'adal'})
                response.raise_for_status()
                item = response.json()['zcash']
                rate = valid_rate(item['kzt'])
                at = item['last_updated_at']
                if rate and type(at) is int and 0 <= time.time() - at <= MAX_AGE:
                    self._kzt, self.updated_at = rate, at
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                # Use a previous quote only within its original freshness window.
                pass
            finally:
                self._lock.release()
        if self.updated_at is None or not 0 <= time.time() - self.updated_at <= MAX_AGE:
            return None
        return self._kzt
