"""US dollar to Australian dollar rate, for showing costs in AUD.

Anthropic bills in USD, so costs are stored in USD and converted for display only.
The rate comes from the European Central Bank's daily reference rates (via the free
Frankfurter service, no key needed), refreshed every few hours. If that can't be
reached, the fixed rate THRIFT_USD_TO_AUD is used instead, and the dashboard says so.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import httpx

from thrift_ai.config import Settings

FX_URL = "https://api.frankfurter.dev/v1/latest?base=USD&symbols=AUD"
CACHE_SECONDS = 6 * 60 * 60
RETRY_AFTER_FAILURE_SECONDS = 10 * 60


@dataclass(frozen=True)
class Rate:
    usd_to_aud: Decimal
    as_of: str | None      # date of the published rate
    source: str            # "ecb" or "fallback"


class FxRates:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self.http = http
        self.settings = settings
        self._rate: Rate | None = None
        self._expires = 0.0

    def _fallback(self) -> Rate:
        return Rate(Decimal(str(self.settings.usd_to_aud)), None, "fallback")

    async def get(self) -> Rate:
        if self._rate is not None and time.monotonic() < self._expires:
            return self._rate
        if not self.settings.fx_live:
            self._rate, self._expires = self._fallback(), time.monotonic() + CACHE_SECONDS
            return self._rate
        try:
            response = await self.http.get(FX_URL, timeout=5.0)
            data = response.json()
            value = Decimal(str(data["rates"]["AUD"]))
            if response.status_code != 200 or not (Decimal("0.5") < value < Decimal("5")):
                raise ValueError("implausible rate")
            self._rate = Rate(value, str(data.get("date") or ""), "ecb")
            self._expires = time.monotonic() + CACHE_SECONDS
        except (httpx.HTTPError, ValueError, KeyError, TypeError, InvalidOperation):
            # Keep a previously fetched live rate if there is one; otherwise use the fallback.
            if self._rate is None or self._rate.source == "fallback":
                self._rate = self._fallback()
            self._expires = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
        return self._rate
