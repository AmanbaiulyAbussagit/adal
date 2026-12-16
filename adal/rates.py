"""ZEC exchange rate for showing amounts in tenge.

Fetched by the server (never by the visitor's browser, so donors' IP
addresses do not reach a third party) and cached. If the rate is unknown,
the page simply shows ZEC only.
"""

from __future__ import annotations

import os
import threading
import time
from decimal import Decimal

import httpx

URL = "https://api.coingecko.com/api/v3/simple/price?ids=zcash&vs_currencies=kzt,usd"


class Rates:
    def __init__(self, ttl: float = 600.0, fixed_kzt: str | None = None, enabled: bool = True):
        self.ttl = ttl
        self.enabled = enabled
        self._fixed = Decimal(fixed_kzt) if fixed_kzt else None
        self._kzt: Decimal | None = None
        self._at = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "Rates":
        mode = os.environ.get("ADAL_RATES", "on")
        return cls(fixed_kzt=os.environ.get("ADAL_KZT_PER_ZEC"), enabled=mode != "off")

    def kzt_per_zec(self) -> Decimal | None:
        if self._fixed is not None:
            return self._fixed
        if not self.enabled:
            return None
        with self._lock:
            if time.monotonic() - self._at < self.ttl:
                return self._kzt
            self._at = time.monotonic()
            try:
                r = httpx.get(URL, timeout=4.0, headers={"User-Agent": "adal"})
                self._kzt = Decimal(str(r.json()["zcash"]["kzt"]))
            except Exception:  # network down, rate limit, format change: keep the last value
                pass
            return self._kzt
