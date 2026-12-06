"""Independent synthetic reference-price and firm-route publication reader.

No order price or caller-supplied relationship is an input to this producer.
Snapshot trade dates are stated data, not reconstructed from timestamps.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class OvernightReference(_Record):
    issue: str
    trade_date: date
    fixed_at: datetime
    official_close: Decimal = Field(gt=0)
    last_round_lot: Decimal = Field(gt=0)
    leverage: Decimal = Field(gt=0)
    regulatory_halt: bool


class FirmClearingRoute(_Record):
    account_id: str
    member: str
    counterparty: str
    kind: Literal["QSR", "CORRESPONDENT_CLEARING", "AGU"]


class _Publication(_Record):
    schema_version: Literal[1]
    synthetic: Literal[True]
    owner: str = Field(min_length=1)
    source: str = Field(min_length=1)
    quotes: tuple[OvernightReference, ...]
    routes: tuple[FirmClearingRoute, ...]


_REFERENCE_PATH = Path(__file__).with_name("market_reference.json")


class SyntheticMarketData:
    def __init__(self) -> None:
        self._document = _Publication.model_validate(json.loads(_REFERENCE_PATH.read_bytes()))

    def reference(self, issue: str, trade_date: date) -> OvernightReference:
        rows = [
            row
            for row in self._document.quotes
            if row.issue == issue and row.trade_date == trade_date
        ]
        if len(rows) != 1:
            raise ValueError("OVERNIGHT_REFERENCE_ABSENT_OR_AMBIGUOUS")
        return rows[0]

    def route(self, account_id: str) -> FirmClearingRoute:
        rows = [row for row in self._document.routes if row.account_id == account_id]
        if len(rows) != 1:
            raise ValueError("CLEARING_ROUTE_ABSENT_OR_AMBIGUOUS")
        return rows[0]
